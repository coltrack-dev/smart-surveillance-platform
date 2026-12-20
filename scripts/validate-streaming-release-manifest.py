#!/usr/bin/env python3
"""Validate that a release manifest matches the protected Compose image env."""

import json
import hashlib
import re
import stat
import subprocess
import sys
from datetime import datetime
from pathlib import Path

EXPECTED = {
    "camera-service": "STREAMING_PRODUCTION_CAMERA_IMAGE",
    "stream-service": "STREAMING_PRODUCTION_STREAM_IMAGE",
    "identity-service": "STREAMING_PRODUCTION_IDENTITY_IMAGE",
    "websocket-service": "STREAMING_PRODUCTION_WEBSOCKET_IMAGE",
    "camera-gateway": "STREAMING_PRODUCTION_GATEWAY_IMAGE",
    "video-ingest-agent": "STREAMING_PRODUCTION_AGENT_IMAGE",
    "broadcast-player": "STREAMING_PRODUCTION_PLAYER_IMAGE",
    "external-gateway": "EXTERNAL_GATEWAY_IMAGE",
    "gateway-agent": "GATEWAY_AGENT_IMAGE",
    "gateway-admin": "GATEWAY_ADMIN_IMAGE",
}
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
THIRD_PARTY = {
    "external-edge": "nginx:1.28.0-alpine",
    "postgres": "postgres:16.13-alpine",
    "keycloak": "quay.io/keycloak/keycloak:26.8.2",
    "kafka": "apache/kafka:3.9.1",
    "rate-limiter": "redis:8.12.0-alpine3.23",
    "mediamtx": "bluenviron/mediamtx:1.13.1",
}


def verify_checksums(manifest_path: Path, image_env_path: Path) -> None:
    sums = manifest_path.parent / "SHA256SUMS"
    if not sums.is_file() or sums.is_symlink():
        raise ValueError("release artifact checksum inventory is missing")
    expected = {manifest_path.name, image_env_path.name}
    entries = {}
    for line in sums.read_text(encoding="utf-8").splitlines():
        digest, separator, name = line.partition("  ")
        if not separator or not re.fullmatch(r"[0-9a-f]{64}", digest) or name in entries:
            raise ValueError("release artifact checksum inventory is malformed")
        entries[name] = digest
    if set(entries) not in (expected, expected | {"player-build-config.env"}):
        raise ValueError("release artifact checksum inventory does not match release files")
    for name, digest in entries.items():
        artifact = manifest_path.parent / name
        if artifact.is_symlink() or not artifact.is_file():
            raise ValueError("release artifact checksum target is not a regular file")
        actual = hashlib.sha256(artifact.read_bytes()).hexdigest()
        if actual != digest:
            raise ValueError("release artifact checksum verification failed")


def read_env(path: Path) -> dict[str, str]:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.is_symlink() or stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError("production env must be a regular mode-0600 file")
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        value = line.strip()
        if not value or value.startswith("#"):
            continue
        key, separator, item = value.partition("=")
        if not separator or not key or key in values:
            raise ValueError("production env has malformed or duplicate entries")
        values[key] = item
    return values


def main() -> int:
    if len(sys.argv) < 3:
        print("usage: validate-streaming-release-manifest.py MANIFEST.json PRODUCTION_ENV [--local] [--offline-import] [--player-build-env FILE]", file=sys.stderr)
        return 2
    try:
        options = sys.argv[3:]
        local = "--local" in options
        offline_import = "--offline-import" in options
        build_env_path = None
        if "--player-build-env" in options:
            index = options.index("--player-build-env")
            if index + 1 >= len(options):
                raise ValueError("player build config path is missing")
            build_env_path = Path(options[index + 1])
            del options[index:index + 2]
        remaining = [option for option in options if option not in {"--local", "--offline-import"}]
        if len(remaining) or (("--local" in options) != local):
            raise ValueError("unsupported manifest validation option")
        manifest = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
        manifest_path, env_path = Path(sys.argv[1]), Path(sys.argv[2])
        env = read_env(env_path)
        if build_env_path is None:
            bundled_build_env = manifest_path.parent / "player-build-config.env"
            if bundled_build_env.is_file() and not bundled_build_env.is_symlink():
                build_env_path = bundled_build_env
        build_env = read_env(build_env_path) if build_env_path else env
        legacy_schema = 2 if local else 1
        unified_schema = 3 if local else 2
        expected_mode = "local" if local else "ghcr"
        unified = manifest.get("schemaVersion") == unified_schema
        legacy = manifest.get("schemaVersion") == legacy_schema
        expected_records = set(EXPECTED) if unified else set(EXPECTED) - {"external-gateway", "gateway-agent", "gateway-admin"}
        if (not (unified or legacy) or manifest.get("mode", "ghcr") != expected_mode
                or manifest.get("platform") != "linux/amd64"):
            raise ValueError("unsupported manifest schema or platform")
        if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+([.-][A-Za-z0-9.-]+)?", manifest.get("releaseVersion", "")):
            raise ValueError("invalid release version")
        if not re.fullmatch(r"[0-9a-f]{40}", manifest.get("sourceRevision", "")):
            raise ValueError("invalid source revision")
        if unified:
            if (not re.fullmatch(r"[0-9a-f]{40}", manifest.get("sourceTree", ""))
                    or manifest.get("workingTree") != {"clean": True}
                    or not re.fullmatch(r"[0-9a-f]{64}", manifest.get("configurationSha256", ""))
                    or not re.fullmatch(r"[0-9a-f]{64}", manifest.get("databaseMigrationInventorySha256", ""))):
                raise ValueError("unified release source/configuration provenance is incomplete")
            try:
                datetime.fromisoformat(manifest.get("createdAt", "").replace("Z", "+00:00"))
            except (AttributeError, ValueError):
                raise ValueError("unified release build timestamp is missing or malformed") from None
            image_env_name = "streaming-local-images.env" if local else "streaming-production-images.env"
            image_env_path = manifest_path.parent / image_env_name
            verify_checksums(manifest_path, image_env_path)
            artifact_env = read_env(image_env_path)
        else:
            artifact_env = {}
        player_config = "\n".join(build_env.get(key, "") for key in (
            "STREAMING_PUBLIC_API_URL", "STREAMING_OIDC_ISSUER_URI", "STREAMING_OIDC_REDIRECT_URI")) + "\n"
        config_hash = hashlib.sha256(player_config.encode("utf-8")).hexdigest()
        if not re.fullmatch(r"[0-9a-f]{64}", manifest.get("playerBuildConfigSha256", "")):
            raise ValueError("manifest is missing the player build configuration fingerprint")
        if config_hash != manifest["playerBuildConfigSha256"]:
            raise ValueError("player image OIDC/API configuration does not match the deployment environment")
        records = manifest.get("images")
        if not isinstance(records, list) or len(records) != len(expected_records):
            raise ValueError("manifest image count does not match its schema")
        by_name = {record.get("name"): record for record in records if isinstance(record, dict)}
        if set(by_name) != expected_records:
            raise ValueError("manifest image set does not match its coordinated release generation")
        for name, variable in EXPECTED.items():
            if name not in expected_records:
                continue
            record = by_name[name]
            digest = record.get("digest", "")
            image = record.get("tag", "").rsplit(":", 1)[0]
            if local:
                expected_ref = record.get("tag", "")
                if (not re.fullmatch(r"surveillance/(?:streaming-[a-z-]+|external-gateway|gateway-agent|gateway-admin):v[0-9]+\.[0-9]+\.[0-9]+(?:[.-][A-Za-z0-9_.-]+)?", expected_ref)
                        or not DIGEST.fullmatch(record.get("imageId", ""))
                        or digest != record.get("imageId") or record.get("reference") != expected_ref):
                    raise ValueError("manifest contains a malformed local image tag or image ID")
                inspected = subprocess.run(["docker", "image", "inspect", "--format", "{{json .}}", expected_ref],
                                           check=False, capture_output=True, text=True)
                try:
                    local_image = json.loads(inspected.stdout) if not inspected.returncode else {}
                except json.JSONDecodeError:
                    local_image = {}
                labels = ((local_image.get("Config") or {}).get("Labels") or {})
                if (inspected.returncode or local_image.get("Id") != record["imageId"]
                        or (unified and labels.get("org.opencontainers.image.revision") != manifest["sourceRevision"])):
                    raise ValueError("local image tag is missing or its image ID does not match the manifest")
            else:
                expected_ref = f"{image}@{digest}"
                if not DIGEST.fullmatch(digest) or record.get("reference") != expected_ref:
                    raise ValueError("manifest contains a malformed immutable image reference")
            if record.get("sourceRevision") != manifest["sourceRevision"]:
                raise ValueError("image source revisions do not match the coordinated release")
            if env.get(variable) != expected_ref:
                raise ValueError("deployment image references do not match the manifest")
            if unified and artifact_env.get(variable) != expected_ref:
                raise ValueError("checksummed release image environment does not match the manifest")
        if unified:
            dependencies = manifest.get("thirdPartyImages")
            dependency_by_name = {item.get("name"): item for item in dependencies if isinstance(item, dict)}
            if len(dependencies) != len(THIRD_PARTY) or set(dependency_by_name) != set(THIRD_PARTY):
                raise ValueError("third-party image inventory is incomplete")
            for name, tag in THIRD_PARTY.items():
                record = dependency_by_name[name]
                if record.get("tag") != tag or not DIGEST.fullmatch(record.get("imageId", "")):
                    raise ValueError("third-party image identity does not match the maintained inventory")
                registry_digests = record.get("registryDigests")
                if not isinstance(registry_digests, list) or any("@" not in item or not DIGEST.fullmatch(item.rsplit("@", 1)[1]) for item in registry_digests):
                    raise ValueError("third-party registry digest evidence is malformed")
                inspected = subprocess.run(["docker", "image", "inspect", "--format", "{{json .}}", tag],
                                           check=False, capture_output=True, text=True)
                try:
                    image = json.loads(inspected.stdout) if not inspected.returncode else {}
                except json.JSONDecodeError:
                    image = {}
                observed_digests = sorted(image.get("RepoDigests") or [])
                expected_digests = sorted(registry_digests)
                digest_mismatch = not set(expected_digests).issubset(observed_digests)
                if (inspected.returncode or image.get("Id") != record["imageId"]
                        or (expected_digests and observed_digests and digest_mismatch)
                        or (expected_digests and not observed_digests and not offline_import)):
                    raise ValueError(f"installed third-party image identity differs from the release manifest: {name}")
        print(json.dumps({"result": "PASS", "releaseVersion": manifest["releaseVersion"],
                          "sourceRevision": manifest["sourceRevision"], "applicationImages": len(records)}))
        return 0
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        print(f"release manifest validation failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
