#!/usr/bin/env python3
"""Verify loaded Docker images against a checksummed Docker/OCI image archive."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import subprocess
import sys
import tarfile
import zlib
from pathlib import Path
from typing import Any, Callable


DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
SCOPES = {
    "external-gateway": {"external-gateway", "gateway-admin", "external-edge"},
    "gateway-agent": {"gateway-agent", "gateway-admin"},
}
PLATFORM = {"os": "linux", "architecture": "amd64"}
MAX_ARCHIVE_BYTES = 2 * 1024 * 1024 * 1024
MAX_JSON_BYTES = 32 * 1024 * 1024


class VerificationError(ValueError):
    pass


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def canonical_reference(reference: str) -> str:
    value = reference.removeprefix("https://").removeprefix("http://")
    if "@" in value:
        value = value.split("@", 1)[0]
    if "/" not in value:
        name, separator, tag = value.partition(":")
        value = "docker.io/library/" + name + (separator + tag if separator else "")
    else:
        first = value.split("/", 1)[0]
        if "." not in first and ":" not in first and first != "localhost":
            value = "docker.io/" + value
    if value.startswith("index.docker.io/"):
        value = "docker.io/" + value[len("index.docker.io/"):]
    return value


class Archive:
    def __init__(self, path: Path):
        try:
            self.tar = tarfile.open(path, "r:*")
        except (OSError, tarfile.TarError) as error:
            raise VerificationError("image archive is not a readable tar file") from error
        self.members: dict[str, tarfile.TarInfo] = {}
        for member in self.tar.getmembers():
            if member.name in self.members:
                raise VerificationError("image archive contains duplicate member names")
            if not member.isfile() and member.name not in {"./"}:
                continue
            if member.name.startswith("/") or ".." in Path(member.name).parts:
                raise VerificationError("image archive contains an unsafe member path")
            self.members[member.name] = member

    def close(self) -> None:
        self.tar.close()

    def __del__(self) -> None:
        try:
            self.close()
        except (AttributeError, OSError):
            pass

    def read(self, name: str, *, limit: int = MAX_JSON_BYTES) -> bytes:
        member = self.members.get(name)
        if member is None or not member.isfile():
            raise VerificationError("image archive is missing a referenced file")
        if member.size > limit:
            raise VerificationError("image archive metadata exceeds its size limit")
        stream = self.tar.extractfile(member)
        if stream is None:
            raise VerificationError("image archive file could not be read")
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise VerificationError("image archive metadata exceeds its size limit")
        return data

    def json(self, name: str) -> dict[str, Any]:
        try:
            value = json.loads(self.read(name))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise VerificationError("image archive contains invalid JSON metadata") from error
        if not isinstance(value, dict):
            raise VerificationError("image archive JSON metadata has the wrong shape")
        return value

    def blob(self, descriptor: dict[str, Any]) -> bytes:
        digest = descriptor.get("digest")
        if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
            raise VerificationError("image descriptor has an invalid digest")
        name = "blobs/sha256/" + digest.split(":", 1)[1]
        data = self.read(name, limit=MAX_JSON_BYTES)
        if sha256_bytes(data) != digest:
            raise VerificationError("image archive blob digest mismatch")
        if "size" in descriptor and descriptor["size"] != len(data):
            raise VerificationError("image archive blob size mismatch")
        return data

    def layer_diff_id(self, descriptor: dict[str, Any]) -> str:
        digest = descriptor.get("digest")
        if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
            raise VerificationError("image layer descriptor has an invalid digest")
        name = "blobs/sha256/" + digest.split(":", 1)[1]
        member = self.members.get(name)
        if member is None or not member.isfile() or member.size > 512 * 1024 * 1024:
            raise VerificationError("image layer is missing or exceeds the layer size limit")
        if "size" in descriptor and descriptor["size"] != member.size:
            raise VerificationError("image layer size differs from its descriptor")
        source = self.tar.extractfile(member)
        if source is None:
            raise VerificationError("image layer could not be opened")
        media_type = str(descriptor.get("mediaType", ""))
        compressed_hash = hashlib.sha256()
        diff_hash = hashlib.sha256()
        compressed = "gzip" in media_type
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS) if compressed else None
        while True:
            chunk = source.read(1024 * 1024)
            if not chunk:
                break
            compressed_hash.update(chunk)
            try:
                decoded = decoder.decompress(chunk) if decoder else chunk
            except zlib.error as error:
                raise VerificationError("image layer gzip stream is invalid") from error
            diff_hash.update(decoded)
        if decoder is not None:
            try:
                diff_hash.update(decoder.flush())
            except zlib.error as error:
                raise VerificationError("image layer gzip stream is invalid") from error
            if not decoder.eof or decoder.unused_data:
                raise VerificationError("image layer gzip stream is truncated or has trailing data")
        actual_digest = "sha256:" + compressed_hash.hexdigest()
        if actual_digest != digest:
            raise VerificationError("image layer compressed digest mismatch")
        return "sha256:" + diff_hash.hexdigest()


def canonical_config(config: dict[str, Any]) -> dict[str, Any]:
    """Keep all OCI/Docker runtime config keys, preserving absent vs explicit values."""
    return config


def diff_id_for_layer(archive: Archive, descriptor: dict[str, Any]) -> str:
    media_type = str(descriptor.get("mediaType", ""))
    if "zstd" in media_type:
        raise VerificationError("zstd-compressed image layers are unsupported by this verifier")
    return archive.layer_diff_id(descriptor)


def selected_record(manifest: dict[str, Any], name: str) -> dict[str, Any]:
    rows = manifest.get("images", []) + manifest.get("thirdPartyImages", [])
    matches = [item for item in rows if isinstance(item, dict) and item.get("name") == name]
    if len(matches) != 1:
        raise VerificationError(f"release manifest must contain exactly one {name} record")
    return matches[0]


def expected_record_digest(record: dict[str, Any]) -> str:
    image_id = record.get("imageId")
    digest = record.get("digest")
    if not isinstance(image_id, str) or not DIGEST.fullmatch(image_id):
        raise VerificationError("release image identity is malformed")
    if digest is not None and digest != image_id:
        raise VerificationError("release digest and imageId disagree")
    repo_digests = record.get("registryDigests", [])
    if repo_digests:
        refs = [item for item in repo_digests if isinstance(item, str) and "@" in item]
        if not refs:
            raise VerificationError("third-party release record lacks a pinned repository digest")
        pinned = refs[0].rsplit("@", 1)[1]
        if pinned != image_id:
            raise VerificationError("third-party imageId differs from its pinned repository digest")
    return image_id


def oci_image(archive: Archive, root_descriptor: dict[str, Any], record: dict[str, Any],
              release: dict[str, Any]) -> dict[str, Any]:
    root_digest = expected_record_digest(record)
    if root_descriptor.get("digest") != root_digest:
        raise VerificationError("OCI image descriptor does not match the release manifest digest")
    root_data = archive.blob(root_descriptor)
    try:
        root = json.loads(root_data)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise VerificationError("OCI image index is invalid") from error

    if root.get("mediaType", "").endswith("image.index.v1+json"):
        candidates = []
        for descriptor in root.get("manifests", []):
            platform = descriptor.get("platform") or {}
            # BuildKit attestations use unknown/unknown and are not runnable images.
            if platform.get("os") == PLATFORM["os"] and platform.get("architecture") == PLATFORM["architecture"]:
                candidates.append(descriptor)
        if len(candidates) != 1:
            raise VerificationError("OCI index must contain exactly one linux/amd64 image descriptor")
        image_descriptor = candidates[0]
    elif root.get("mediaType", "").endswith("image.manifest.v1+json"):
        image_descriptor = root_descriptor
    else:
        raise VerificationError("release image descriptor is neither an OCI image index nor manifest")

    image_bytes = root_data if image_descriptor is root_descriptor else archive.blob(image_descriptor)
    try:
        image_manifest = json.loads(image_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise VerificationError("OCI image manifest is invalid") from error
    config_descriptor = image_manifest.get("config")
    if not isinstance(config_descriptor, dict):
        raise VerificationError("OCI image manifest has no config descriptor")
    config_bytes = archive.blob(config_descriptor)
    config_digest = sha256_bytes(config_bytes)
    try:
        image_config = json.loads(config_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise VerificationError("OCI image config is invalid") from error

    if image_config.get("os") != PLATFORM["os"] or image_config.get("architecture") != PLATFORM["architecture"]:
        raise VerificationError("OCI image config platform differs from linux/amd64")
    rootfs = image_config.get("rootfs") or {}
    diff_ids = rootfs.get("diff_ids")
    layers = image_manifest.get("layers")
    if rootfs.get("type") != "layers" or not isinstance(diff_ids, list) or not isinstance(layers, list):
        raise VerificationError("OCI image root filesystem metadata is incomplete")
    if len(diff_ids) != len(layers):
        raise VerificationError("OCI layer and RootFS DiffID counts differ")
    verified_diff_ids = [diff_id_for_layer(archive, layer) for layer in layers]
    if verified_diff_ids != diff_ids:
        raise VerificationError("OCI image layer content does not match RootFS DiffIDs")

    labels = ((image_config.get("config") or {}).get("Labels") or {})
    if record in release.get("images", []) and labels.get("org.opencontainers.image.revision") != release.get("sourceRevision"):
        raise VerificationError("first-party image source revision label differs from the release")
    return {
        "archiveDigest": root_digest,
        "configDigest": config_digest,
        "config": canonical_config(image_config.get("config") or {}),
        "diffIds": diff_ids,
        "platform": PLATFORM,
        "runtimeConfig": image_config.get("config") or {},
    }


def docker_archive_image(archive: Archive, record: dict[str, Any], release: dict[str, Any]) -> dict[str, Any]:
    try:
        entries = json.loads(archive.read("manifest.json"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise VerificationError("Docker archive manifest is invalid") from error
    if not isinstance(entries, list):
        raise VerificationError("Docker archive manifest has the wrong shape")
    wanted = canonical_reference(str(record.get("reference") or record.get("tag") or ""))
    matches = [item for item in entries if any(canonical_reference(str(tag)) == wanted for tag in item.get("RepoTags", []))]
    if len(matches) != 1:
        raise VerificationError("Docker archive must contain exactly one matching repository tag")
    entry = matches[0]
    config_bytes = archive.read(str(entry.get("Config")))
    config_digest = sha256_bytes(config_bytes)
    if expected_record_digest(record) != config_digest:
        raise VerificationError("Docker archive config digest differs from the release manifest")
    try:
        image_config = json.loads(config_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise VerificationError("Docker archive image config is invalid") from error
    if image_config.get("os") != PLATFORM["os"] or image_config.get("architecture") != PLATFORM["architecture"]:
        raise VerificationError("Docker archive image platform differs from linux/amd64")
    diff_ids = ((image_config.get("rootfs") or {}).get("diff_ids"))
    layers = entry.get("Layers")
    if not isinstance(diff_ids, list) or not isinstance(layers, list) or len(diff_ids) != len(layers):
        raise VerificationError("Docker archive layer metadata is incomplete")
    verified_diff_ids = []
    for layer in layers:
        raw = archive.read(str(layer), limit=MAX_ARCHIVE_BYTES)
        if raw[:2] == b"\x1f\x8b":
            try:
                raw = gzip.decompress(raw)
            except (OSError, EOFError) as error:
                raise VerificationError("Docker archive layer could not be decompressed") from error
        verified_diff_ids.append(sha256_bytes(raw))
    if verified_diff_ids != diff_ids:
        raise VerificationError("Docker archive layer content does not match RootFS DiffIDs")
    labels = ((image_config.get("config") or {}).get("Labels") or {})
    if record in release.get("images", []) and labels.get("org.opencontainers.image.revision") != release.get("sourceRevision"):
        raise VerificationError("first-party image source revision label differs from the release")
    return {
        "archiveDigest": config_digest,
        "configDigest": config_digest,
        "config": image_config.get("config") or {},
        "diffIds": diff_ids,
        "platform": PLATFORM,
        "runtimeConfig": image_config.get("config") or {},
    }


def verify_image_archive(archive: Archive, record: dict[str, Any], release: dict[str, Any]) -> dict[str, Any]:
    if "index.json" in archive.members:
        index = archive.json("index.json")
        wanted = canonical_reference(str(record.get("reference") or record.get("tag") or ""))
        matches = []
        for descriptor in index.get("manifests", []):
            annotations = descriptor.get("annotations") or {}
            name = annotations.get("io.containerd.image.name")
            if name and canonical_reference(str(name)) == wanted:
                matches.append(descriptor)
        if len(matches) != 1:
            raise VerificationError("OCI archive must contain exactly one matching image reference")
        return oci_image(archive, matches[0], record, release)
    if "manifest.json" in archive.members:
        return docker_archive_image(archive, record, release)
    raise VerificationError("archive is neither an OCI layout tar nor Docker save archive")


def normalize_config(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: normalize_config(item) for key, item in value.items()}
    if isinstance(value, list):
        return [normalize_config(item) for item in value]
    return value


def docker_inspect(reference: str, runner: Callable[..., subprocess.CompletedProcess[str]]) -> dict[str, Any]:
    result = runner(["docker", "image", "inspect", reference], capture_output=True, text=True, check=False)
    if result.returncode:
        raise VerificationError("selected image reference is not loaded in Docker")
    try:
        rows = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise VerificationError("Docker image inspect returned invalid JSON") from error
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        raise VerificationError("Docker image inspect returned an unexpected image count")
    return rows[0]


def verify_loaded_image(reference: str, identity: dict[str, Any],
                        runner: Callable[..., subprocess.CompletedProcess[str]]) -> dict[str, Any]:
    image = docker_inspect(reference, runner)
    config_digest = identity["configDigest"]
    accepted_ids = {config_digest, identity["archiveDigest"]}
    if image.get("Id") not in accepted_ids:
        raise VerificationError("Docker image ID matches neither the verified config nor OCI index digest")
    if image.get("Os") != PLATFORM["os"] or image.get("Architecture") != PLATFORM["architecture"]:
        raise VerificationError("loaded Docker image platform differs from linux/amd64")
    rootfs = image.get("RootFS") or {}
    if rootfs.get("Type") != "layers" or rootfs.get("Layers") != identity["diffIds"]:
        raise VerificationError("loaded Docker image RootFS DiffIDs differ from the verified archive")
    docker_config = image.get("Config") or {}
    archive_config = identity["config"]
    for key, value in archive_config.items():
        if normalize_config(docker_config.get(key)) != normalize_config(value):
            raise VerificationError(f"loaded Docker image runtime configuration differs from archive: {key}")
    return image


def verify(manifest_path: Path, archive_path: Path, archive_sha256: str, scope: str,
           runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run) -> list[dict[str, Any]]:
    try:
        release = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise VerificationError("release manifest is unreadable or invalid") from error
    if not isinstance(release, dict) or release.get("platform") != "linux/amd64":
        raise VerificationError("release manifest is not a linux/amd64 release")
    if not re.fullmatch(r"[0-9a-f]{64}", archive_sha256):
        raise VerificationError("expected archive SHA-256 is malformed")
    if archive_path.stat().st_size > MAX_ARCHIVE_BYTES:
        raise VerificationError("image archive exceeds the configured size bound")
    if sha256_file(archive_path) != archive_sha256:
        raise VerificationError("image archive SHA-256 differs from its supplied checksum")
    try:
        archive = Archive(archive_path)
    except (OSError, tarfile.TarError) as error:
        raise VerificationError("image archive could not be opened") from error
    results = []
    for name in sorted(SCOPES[scope]):
        record = selected_record(release, name)
        reference = record.get("reference") or record.get("tag")
        if not isinstance(reference, str) or not reference:
            raise VerificationError("release image reference is missing")
        identity = verify_image_archive(archive, record, release)
        image = verify_loaded_image(reference, identity, runner)
        config = identity["runtimeConfig"]
        env = config.get("Env") or []
        labels = config.get("Labels") or {}
        results.append({
            "name": name,
            "reference": reference,
            "dockerImageId": image.get("Id"),
            "archiveImageDigest": identity["archiveDigest"],
            "configDigest": identity["configDigest"],
            "platform": "linux/amd64",
            "rootfsDiffIds": identity["diffIds"],
            "entrypoint": config.get("Entrypoint"),
            "command": config.get("Cmd"),
            "user": config.get("User"),
            "workingDirectory": config.get("WorkingDir"),
            "environmentSha256": hashlib.sha256(json.dumps(env, separators=(",", ":")).encode()).hexdigest(),
            "labels": labels,
        })
    archive.tar.close()
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--archive-sha256", required=True)
    parser.add_argument("--scope", required=True, choices=sorted(SCOPES))
    args = parser.parse_args()
    try:
        result = verify(args.manifest, args.archive, args.archive_sha256, args.scope)
        print(json.dumps({"result": "PASS", "scope": args.scope, "images": result}, sort_keys=True))
        return 0
    except (OSError, VerificationError, KeyError, TypeError) as error:
        print(f"portable image identity verification failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
