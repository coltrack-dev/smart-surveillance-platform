#!/usr/bin/env python3
"""Export/load coordinated local Streaming images without a registry.

The export is one Docker archive for all requested releases, so common layers
are stored once. Transfer the completed directory with resumable rsync over SSH.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


EXPECTED_IMAGES = {
    "camera-service",
    "stream-service",
    "identity-service",
    "websocket-service",
    "camera-gateway",
    "video-ingest-agent",
    "broadcast-player",
    "external-gateway",
    "gateway-agent",
    "gateway-admin",
}
INFRASTRUCTURE_IMAGES = {
    "EXTERNAL_EDGE_IMAGE": (["edge"], "external-edge"),
    "STREAMING_PRODUCTION_POSTGRES_IMAGE": (["streaming-postgres", "keycloak-postgres"], "postgres"),
    "STREAMING_PRODUCTION_KEYCLOAK_IMAGE": (["keycloak"], "keycloak"),
    "STREAMING_PRODUCTION_KAFKA_IMAGE": (["kafka"], "kafka"),
    "STREAMING_PRODUCTION_REDIS_IMAGE": (["playback-rate-limiter"], "redis"),
    "STREAMING_PRODUCTION_MEDIAMTX_IMAGE": (["mediamtx"], "mediamtx"),
}
GATEWAY_IMAGES = {"external-gateway", "gateway-agent", "gateway-admin"}
LOCAL_TAG = re.compile(r"^surveillance/(?:streaming-[a-z-]+|external-gateway|gateway-agent|gateway-admin):v[0-9]+\.[0-9]+\.[0-9]+(?:[.-][A-Za-z0-9_.-]+)?$")
IMAGE_ID = re.compile(r"^sha256:[0-9a-f]{64}$")
REVISION = re.compile(r"^[0-9a-f]{40}$")
RELEASE_VERSION = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+([.-][A-Za-z0-9.-]+)?$")


def run(args: list[str], *, capture: bool = True) -> str:
    result = subprocess.run(args, check=False, text=True,
                            stdout=subprocess.PIPE if capture else None,
                            stderr=subprocess.PIPE if capture else None)
    if result.returncode:
        raise ValueError(f"command failed: {Path(args[0]).name}")
    return result.stdout or ""


def read_release(path: Path) -> tuple[dict, list[dict]]:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if (manifest.get("schemaVersion") not in (2, 3) or manifest.get("mode") != "local"
            or manifest.get("platform") != "linux/amd64"
            or not RELEASE_VERSION.fullmatch(manifest.get("releaseVersion", ""))
            or not REVISION.fullmatch(manifest.get("sourceRevision", ""))):
        raise ValueError(f"unsupported local release manifest: {path.name}")
    records = manifest.get("images")
    expected = EXPECTED_IMAGES if manifest["schemaVersion"] == 3 else EXPECTED_IMAGES - GATEWAY_IMAGES
    if not isinstance(records, list) or len(records) != len(expected):
        raise ValueError(f"release image count does not match its schema: {path.name}")
    by_name = {record.get("name"): record for record in records if isinstance(record, dict)}
    if set(by_name) != expected:
        raise ValueError(f"release image set is invalid: {path.name}")
    for name, record in by_name.items():
        tag = record.get("tag", "")
        image_id = record.get("imageId", "")
        if (not LOCAL_TAG.fullmatch(tag) or not IMAGE_ID.fullmatch(image_id)
                or record.get("digest") != image_id or record.get("reference") != tag
                or record.get("sourceRevision") != manifest["sourceRevision"]):
            raise ValueError(f"invalid image record in {path.name}: {name}")
    image_env = path.parent / "streaming-local-images.env"
    info = image_env.lstat()
    if not image_env.is_file() or image_env.is_symlink() or info.st_mode & 0o077:
        raise ValueError(f"release image environment must be a private regular file: {image_env}")
    player_config = path.parent / "player-build-config.env"
    if player_config.exists() or player_config.is_symlink():
        config_info = player_config.lstat()
        if not player_config.is_file() or player_config.is_symlink() or config_info.st_mode & 0o077:
            raise ValueError(f"player build configuration must be a private regular file: {player_config}")
        values = {}
        for line in player_config.read_text(encoding="utf-8").splitlines():
            if not line or line.lstrip().startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key in values:
                raise ValueError("player build configuration contains duplicate entries")
            values[key] = value
        required = ("STREAMING_PUBLIC_API_URL", "STREAMING_OIDC_ISSUER_URI", "STREAMING_OIDC_REDIRECT_URI")
        fingerprint = hashlib.sha256(("\n".join(values.get(key, "") for key in required) + "\n").encode()).hexdigest()
        if any(not values.get(key) for key in required) or fingerprint != manifest.get("playerBuildConfigSha256"):
            raise ValueError("player build configuration does not match the release manifest")
    return manifest, [by_name[name] for name in sorted(by_name)]


def image_status(record: dict) -> str | None:
    result = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", record["tag"]],
                            check=False, capture_output=True, text=True)
    if result.returncode:
        return None
    return result.stdout.strip()


def parse_image_environment(path: Path) -> dict[str, str]:
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.lstrip().startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key in INFRASTRUCTURE_IMAGES:
            values[key] = value.strip().strip("\"'")
    return values


def extend_infrastructure(root: Path, environment_files: list[Path]) -> None:
    verify_checksums(root)
    if not environment_files:
        raise ValueError("at least one rendered release environment is required")
    environments = [parse_image_environment(path) for path in environment_files]
    legacy_keys = set(INFRASTRUCTURE_IMAGES) - {"EXTERNAL_EDGE_IMAGE"}
    has_unified_release = any(
        json.loads(path.read_text(encoding="utf-8")).get("schemaVersion") == 3
        for path in (root / "releases").glob("*/release-manifest.json")
    )
    allowed_keys = {frozenset(INFRASTRUCTURE_IMAGES)} if has_unified_release else {
        frozenset(INFRASTRUCTURE_IMAGES), frozenset(legacy_keys)
    }
    if any(frozenset(item) not in allowed_keys for item in environments):
        raise ValueError("release environment is missing a required pinned infrastructure reference")
    if any(item != environments[0] for item in environments[1:]):
        raise ValueError("accepted releases use different infrastructure references")

    records = []
    source_tags = []
    image_inventory = {key: value for key, value in INFRASTRUCTURE_IMAGES.items()
                       if key in environments[0]}
    for variable, (services, short_name) in image_inventory.items():
        reference = environments[0][variable]
        if not re.fullmatch(r"[A-Za-z0-9./:_-]+@sha256:[0-9a-f]{64}", reference):
            raise ValueError(f"invalid immutable image reference for {variable}")
        inspected = json.loads(run(["docker", "image", "inspect", reference]))[0]
        image_id = inspected.get("Id", "")
        if not IMAGE_ID.fullmatch(image_id) or image_id != "sha256:" + reference.rsplit("sha256:", 1)[1]:
            raise ValueError(f"cached image does not match pinned digest for {variable}")
        repo_digest = reference
        tags = inspected.get("RepoTags") or []
        digests = inspected.get("RepoDigests") or []
        if repo_digest not in digests:
            raise ValueError(f"cached image lacks expected repository digest for {variable}")
        matching_tags = [tag for tag in tags if tag.split(":", 1)[0] == reference.split("@", 1)[0]]
        if not matching_tags:
            raise ValueError(f"cached image has no saveable repository tag for {variable}")
        source_tag = sorted(matching_tags)[0]
        source_tags.append(source_tag)
        records.append({"variable": variable, "services": services, "reference": reference,
                        "sourceTag": source_tag, "localTag": f"surveillance/offline-{short_name}:phase38f1",
                        "imageId": image_id})

    archive = root / "infrastructure-images.tar"
    manifest_path = root / "infrastructure-images.json"
    compose_path = root / "docker-compose.streaming.offline.yml"
    if any(path.exists() for path in (archive, manifest_path, compose_path)):
        raise ValueError("infrastructure bundle files already exist; refusing to overwrite")
    with tempfile.NamedTemporaryFile(prefix="infra-images-", suffix=".tar", dir=root, delete=False) as stream:
        temporary_archive = Path(stream.name)
    temporary_archive.unlink()
    run(["docker", "image", "save", "--output", str(temporary_archive), *source_tags], capture=False)
    temporary_archive.chmod(0o600)
    os.replace(temporary_archive, archive)
    manifest_path.write_text(json.dumps({"schemaVersion": 1, "images": records}, indent=2) + "\n", encoding="utf-8")
    manifest_path.chmod(0o600)
    services = "\n".join(
        f"  {service}:\n    image: {item['localTag']}\n    pull_policy: never"
        for item in records for service in item["services"]
    )
    compose_path.write_text("# Offline image aliases; generated from the pinned infrastructure manifest.\nservices:\n" + services + "\n", encoding="utf-8")
    compose_path.chmod(0o600)
    shutil.copyfile(Path(__file__).resolve(), root / "streaming-release-image-bundle.py")
    (root / "streaming-release-image-bundle.py").chmod(0o600)
    checksum_files(root)
    verify_checksums(root)


def refresh_bundle_helper(root: Path) -> None:
    if not (root / "images.tar").is_file() or not (root / "source.bundle").is_file():
        raise ValueError("bundle image archive or source history is missing")
    shutil.copyfile(Path(__file__).resolve(), root / "streaming-release-image-bundle.py")
    (root / "streaming-release-image-bundle.py").chmod(0o600)
    checksum_files(root)
    verify_checksums(root)


def validate_infrastructure(root: Path, *, aliases: bool = False) -> None:
    manifest_path = root / "infrastructure-images.json"
    if not manifest_path.is_file():
        return
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    records = manifest.get("images", [])
    has_unified_release = any(
        json.loads(path.read_text(encoding="utf-8")).get("schemaVersion") == 3
        for path in (root / "releases").glob("*/release-manifest.json")
    )
    valid_counts = {len(INFRASTRUCTURE_IMAGES)} if has_unified_release else {
        len(INFRASTRUCTURE_IMAGES), len(INFRASTRUCTURE_IMAGES) - 1
    }
    if manifest.get("schemaVersion") != 1 or len(records) not in valid_counts:
        raise ValueError("infrastructure image manifest is invalid")
    for record in records:
        reference = record["localTag"] if aliases else record["sourceTag"]
        actual = image_status({"tag": reference})
        if actual != record["imageId"]:
            raise ValueError(f"infrastructure image is missing or has a different ID: {record['variable']}")


def validate_images(releases: list[tuple[Path, dict, list[dict]]], *, allow_missing: bool) -> list[str]:
    refs: dict[str, str] = {}
    for _, _, records in releases:
        for record in records:
            prior = refs.setdefault(record["tag"], record["imageId"])
            if prior != record["imageId"]:
                raise ValueError("two manifests assign different IDs to the same image tag")
    missing = []
    for tag, expected in refs.items():
        actual = image_status({"tag": tag})
        if actual is None and allow_missing:
            missing.append(tag)
        elif actual != expected:
            raise ValueError(f"local image is missing or does not match manifest: {tag}")
    return list(refs)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def checksum_files(root: Path) -> None:
    files = sorted(path for path in root.rglob("*") if path.is_file() and path.name != "SHA256SUMS")
    (root / "SHA256SUMS").write_text("".join(f"{sha256(path)}  {path.relative_to(root).as_posix()}\n" for path in files),
                                    encoding="utf-8")
    (root / "SHA256SUMS").chmod(0o600)


def verify_checksums(root: Path) -> None:
    sums = root / "SHA256SUMS"
    if not sums.is_file() or sums.is_symlink():
        raise ValueError("bundle checksum inventory is missing")
    entries = {}
    for line in sums.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  ([A-Za-z0-9_./-]+)", line)
        if not match or ".." in Path(match.group(2)).parts:
            raise ValueError("bundle checksum inventory is malformed")
        entries[match.group(2)] = match.group(1)
    actual = {path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file() and path.name != "SHA256SUMS"}
    if actual != set(entries):
        raise ValueError("bundle files do not match checksum inventory")
    for relative, expected in entries.items():
        target = root / relative
        if target.is_symlink() or not target.is_file() or sha256(target) != expected:
            raise ValueError("bundle checksum verification failed")
    if "images.tar" not in entries or "source.bundle" not in entries:
        raise ValueError("bundle is missing its Docker image archive or source history")


def verify_source_bundle(bundle: Path, revisions: list[str]) -> None:
    with tempfile.TemporaryDirectory(prefix="streaming-source-verify-") as temporary:
        repository = Path(temporary) / "source.git"
        run(["git", "clone", "--quiet", "--bare", str(bundle), str(repository)])
        for revision in revisions:
            run(["git", "-C", str(repository), "cat-file", "-e", f"{revision}^{{commit}}"])


def load_bundle(root: Path, releases: list[tuple[Path, dict, list[dict]]] | None = None) -> None:
    verify_checksums(root)
    bundle_releases = []
    for manifest_path in sorted((root / "releases").glob("*/release-manifest.json")):
        manifest, records = read_release(manifest_path)
        bundle_releases.append((manifest_path, manifest, records))
    if not bundle_releases:
        raise ValueError("bundle contains no release manifests")
    verify_source_bundle(root / "source.bundle", [item[1]["sourceRevision"] for item in bundle_releases])
    # Reject conflicting tags before docker load, which can otherwise retag an image.
    refs = validate_images(bundle_releases, allow_missing=True)
    run(["docker", "load", "--input", str(root / "images.tar")], capture=False)
    validate_images(bundle_releases, allow_missing=False)
    infrastructure_manifest = root / "infrastructure-images.json"
    if infrastructure_manifest.exists():
        for record in json.loads(infrastructure_manifest.read_text(encoding="utf-8"))["images"]:
            existing = image_status({"tag": record["sourceTag"]})
            if existing not in (None, record["imageId"]):
                raise ValueError(f"refusing to overwrite conflicting infrastructure image tag: {record['sourceTag']}")
        run(["docker", "load", "--input", str(root / "infrastructure-images.tar")], capture=False)
        validate_infrastructure(root)
        for record in json.loads(infrastructure_manifest.read_text(encoding="utf-8"))["images"]:
            existing = image_status({"tag": record["localTag"]})
            if existing not in (None, record["imageId"]):
                raise ValueError(f"refusing to overwrite conflicting local image alias: {record['localTag']}")
            if existing is None:
                run(["docker", "image", "tag", record["sourceTag"], record["localTag"]])
        validate_infrastructure(root, aliases=True)
    print(json.dumps({"result": "PASS", "loadedTags": len(refs),
                      "releases": [item[1]["releaseVersion"] for item in bundle_releases]}))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("preflight", help="verify manifests, local image IDs and Git source reachability")
    check.add_argument("--manifest", action="append", required=True, type=Path)
    check.add_argument("--git-repository", required=True, type=Path)
    check.add_argument("--git-ref", default="HEAD")
    export = commands.add_parser("export", help="create one archive containing all release images and metadata")
    export.add_argument("--manifest", action="append", required=True, type=Path)
    export.add_argument("--git-repository", required=True, type=Path)
    export.add_argument("--git-ref", default="HEAD")
    export.add_argument("--output-directory", required=True, type=Path)
    load = commands.add_parser("load", help="verify and import an exported bundle without registry access")
    load.add_argument("--bundle-directory", required=True, type=Path)
    verify = commands.add_parser("verify", help="verify bundle checksums and local image IDs")
    verify.add_argument("--bundle-directory", required=True, type=Path)
    verify.add_argument("--images", action="store_true")
    extend = commands.add_parser("extend-infrastructure", help="add pinned offline infrastructure images to an existing bundle")
    extend.add_argument("--bundle-directory", required=True, type=Path)
    extend.add_argument("--environment-file", action="append", required=True, type=Path)
    refresh = commands.add_parser("refresh-helper", help="update the bundled verifier and checksum inventory")
    refresh.add_argument("--bundle-directory", required=True, type=Path)
    args = parser.parse_args()

    try:
        if args.command == "verify":
            verify_checksums(args.bundle_directory)
            releases = []
            for manifest_path in sorted((args.bundle_directory / "releases").glob("*/release-manifest.json")):
                manifest, records = read_release(manifest_path)
                releases.append((manifest_path, manifest, records))
            if not releases:
                raise ValueError("bundle contains no release manifests")
            verify_source_bundle(args.bundle_directory / "source.bundle",
                                 [item[1]["sourceRevision"] for item in releases])
            if args.images:
                validate_images(releases, allow_missing=False)
                validate_infrastructure(args.bundle_directory)
            print(json.dumps({"result": "PASS", "releases": [item[1]["releaseVersion"] for item in releases]}))
            return 0

        if args.command == "extend-infrastructure":
            extend_infrastructure(args.bundle_directory.resolve(), [path.resolve() for path in args.environment_file])
            validate_infrastructure(args.bundle_directory.resolve())
            print(json.dumps({"result": "PASS", "infrastructureImages": len(INFRASTRUCTURE_IMAGES),
                              "bundleDirectory": str(args.bundle_directory.resolve())}))
            return 0

        if args.command == "refresh-helper":
            refresh_bundle_helper(args.bundle_directory.resolve())
            print(json.dumps({"result": "PASS", "bundleDirectory": str(args.bundle_directory.resolve())}))
            return 0

        if args.command == "load":
            load_bundle(args.bundle_directory.resolve())
            return 0

        releases = []
        for manifest_path in args.manifest:
            manifest, records = read_release(manifest_path)
            releases.append((manifest_path.resolve(), manifest, records))
        if len({item[1]["releaseVersion"] for item in releases}) != len(releases):
            raise ValueError("release versions must be unique in one image bundle")
        refs = validate_images(releases, allow_missing=False)
        repo = args.git_repository.resolve()
        revision = run(["git", "-C", str(repo), "rev-parse", args.git_ref]).strip()
        if not REVISION.fullmatch(revision):
            raise ValueError("source bundle ref did not resolve to a commit")
        for _, manifest, _ in releases:
            run(["git", "-C", str(repo), "merge-base", "--is-ancestor", manifest["sourceRevision"], revision])
        if args.command == "preflight":
            print(json.dumps({"result": "PASS", "releases": [item[1]["releaseVersion"] for item in releases],
                              "imageTags": len(refs), "sourceBundleHead": revision}))
            return 0

        output = args.output_directory.resolve()
        partial = output.with_name(output.name + ".partial")
        if output.exists() or partial.exists():
            raise ValueError("bundle destination or partial bundle already exists; refusing to overwrite")
        output.parent.mkdir(parents=True, exist_ok=True)
        partial.mkdir(mode=0o700)
        try:
            (partial / "releases").mkdir(mode=0o700)
            for manifest_path, manifest, _ in releases:
                release_dir = partial / "releases" / manifest["releaseVersion"]
                release_dir.mkdir(mode=0o700)
                shutil.copyfile(manifest_path, release_dir / "release-manifest.json")
                shutil.copyfile(manifest_path.parent / "streaming-local-images.env", release_dir / "streaming-local-images.env")
                player_config = manifest_path.parent / "player-build-config.env"
                if player_config.is_file() and not player_config.is_symlink():
                    shutil.copyfile(player_config, release_dir / "player-build-config.env")
                    (release_dir / "player-build-config.env").chmod(0o600)
                (release_dir / "release-manifest.json").chmod(0o600)
                (release_dir / "streaming-local-images.env").chmod(0o600)
            run(["docker", "save", "--output", str(partial / "images.tar"), *refs], capture=False)
            (partial / "images.tar").chmod(0o600)
            run(["git", "-C", str(repo), "bundle", "create", str(partial / "source.bundle"), args.git_ref], capture=False)
            run(["git", "bundle", "verify", str(partial / "source.bundle")])
            (partial / "source.bundle").chmod(0o600)
            verify_source_bundle(partial / "source.bundle", [item[1]["sourceRevision"] for item in releases])
            shutil.copyfile(Path(__file__).resolve(), partial / "streaming-release-image-bundle.py")
            (partial / "streaming-release-image-bundle.py").chmod(0o600)
            checksum_files(partial)
            verify_checksums(partial)
            os.replace(partial, output)
        except Exception:
            # Keep a named partial directory for diagnosis and resumable file transfer.
            raise
        print(json.dumps({"result": "PASS", "bundleDirectory": str(output), "imageTags": len(refs),
                          "releases": [item[1]["releaseVersion"] for item in releases],
                          "sourceBundleHead": revision, "imageArchiveBytes": (output / "images.tar").stat().st_size}))
        return 0
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        print(f"release bundle operation failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
