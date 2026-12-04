#!/usr/bin/env python3
"""Validate that a release manifest matches the protected Compose image env."""

import json
import hashlib
import re
import stat
import subprocess
import sys
from pathlib import Path

EXPECTED = {
    "camera-service": "STREAMING_PRODUCTION_CAMERA_IMAGE",
    "stream-service": "STREAMING_PRODUCTION_STREAM_IMAGE",
    "identity-service": "STREAMING_PRODUCTION_IDENTITY_IMAGE",
    "websocket-service": "STREAMING_PRODUCTION_WEBSOCKET_IMAGE",
    "camera-gateway": "STREAMING_PRODUCTION_GATEWAY_IMAGE",
    "video-ingest-agent": "STREAMING_PRODUCTION_AGENT_IMAGE",
    "broadcast-player": "STREAMING_PRODUCTION_PLAYER_IMAGE",
}
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")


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
    if len(sys.argv) not in (3, 4) or (len(sys.argv) == 4 and sys.argv[3] != "--local"):
        print("usage: validate-streaming-release-manifest.py MANIFEST.json PRODUCTION_ENV [--local]", file=sys.stderr)
        return 2
    try:
        local = len(sys.argv) == 4
        manifest = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
        env = read_env(Path(sys.argv[2]))
        expected_schema = 2 if local else 1
        expected_mode = "local" if local else "ghcr"
        if (manifest.get("schemaVersion") != expected_schema or manifest.get("mode", "ghcr") != expected_mode
                or manifest.get("platform") != "linux/amd64"):
            raise ValueError("unsupported manifest schema or platform")
        if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+([.-][A-Za-z0-9.-]+)?", manifest.get("releaseVersion", "")):
            raise ValueError("invalid release version")
        if not re.fullmatch(r"[0-9a-f]{40}", manifest.get("sourceRevision", "")):
            raise ValueError("invalid source revision")
        player_config = "\n".join(env.get(key, "") for key in (
            "STREAMING_PUBLIC_API_URL", "STREAMING_OIDC_ISSUER_URI", "STREAMING_OIDC_REDIRECT_URI")) + "\n"
        config_hash = hashlib.sha256(player_config.encode("utf-8")).hexdigest()
        if not re.fullmatch(r"[0-9a-f]{64}", manifest.get("playerBuildConfigSha256", "")):
            raise ValueError("manifest is missing the player build configuration fingerprint")
        if config_hash != manifest["playerBuildConfigSha256"]:
            raise ValueError("player image OIDC/API configuration does not match the deployment environment")
        records = manifest.get("images")
        if not isinstance(records, list) or len(records) != len(EXPECTED):
            raise ValueError("manifest must contain exactly seven application images")
        by_name = {record.get("name"): record for record in records if isinstance(record, dict)}
        if set(by_name) != set(EXPECTED):
            raise ValueError("manifest image set does not match the supported Streaming release")
        for name, variable in EXPECTED.items():
            record = by_name[name]
            digest = record.get("digest", "")
            image = record.get("tag", "").rsplit(":", 1)[0]
            if local:
                expected_ref = record.get("tag", "")
                if (not re.fullmatch(r"surveillance/streaming-[a-z-]+:v[0-9]+\.[0-9]+\.[0-9]+(?:[.-][A-Za-z0-9_.-]+)?", expected_ref)
                        or not DIGEST.fullmatch(record.get("imageId", ""))
                        or digest != record.get("imageId") or record.get("reference") != expected_ref):
                    raise ValueError("manifest contains a malformed local image tag or image ID")
                inspected = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", expected_ref],
                                           check=False, capture_output=True, text=True)
                if inspected.returncode or inspected.stdout.strip() != record["imageId"]:
                    raise ValueError("local image tag is missing or its image ID does not match the manifest")
            else:
                expected_ref = f"{image}@{digest}"
                if not DIGEST.fullmatch(digest) or record.get("reference") != expected_ref:
                    raise ValueError("manifest contains a malformed immutable image reference")
            if record.get("sourceRevision") != manifest["sourceRevision"]:
                raise ValueError("image source revisions do not match the coordinated release")
            if env.get(variable) != expected_ref:
                raise ValueError("deployment image references do not match the manifest")
        print(json.dumps({"result": "PASS", "releaseVersion": manifest["releaseVersion"],
                          "sourceRevision": manifest["sourceRevision"], "applicationImages": len(records)}))
        return 0
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        print(f"release manifest validation failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
