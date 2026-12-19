#!/usr/bin/env python3
"""Verify baseline release image identities and record effective infrastructure images."""
import json
import subprocess
import sys
from pathlib import Path

KEYS = {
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


def env_file(path):
    result = {}
    for line in Path(path).read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        key, value = line.split("=", 1)
        if key in result:
            raise ValueError("duplicate image mapping key")
        result[key] = value
    return result


def image_id(ref):
    return subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", ref], text=True).strip()


def main():
    if len(sys.argv) != 6:
        raise SystemExit("usage: validate-backup-offline-images.py ENV MANIFEST MAPPING COMPOSE_JSON OUTPUT")
    env_path, manifest_path, mapping_path, compose_path, output_path = sys.argv[1:]
    env, mapping = env_file(env_path), env_file(mapping_path)
    manifest = json.loads(Path(manifest_path).read_text())
    entries = {entry["name"]: entry for entry in manifest.get("images", [])}
    if set(entries) != set(KEYS):
        raise SystemExit("baseline manifest must contain exactly the ten required release images")
    app_inventory = []
    for name, key in KEYS.items():
        entry = entries[name]
        ref = entry.get("reference")
        if not ref or ref != entry.get("tag") or mapping.get(key) != ref or env.get(key) != ref:
            raise SystemExit(f"offline image reference mismatch: {name}")
        try:
            actual = image_id(ref)
        except subprocess.CalledProcessError as exc:
            raise SystemExit(f"offline image unavailable: {name}") from exc
        if actual != entry.get("imageId") or actual != entry.get("digest"):
            raise SystemExit(f"offline image identity mismatch: {name}")
        app_inventory.append({"name": name, "reference": ref, "imageId": actual})
    compose = json.loads(Path(compose_path).read_text())
    infra = []
    app_refs = {item["reference"] for item in app_inventory}
    for service, config in sorted(compose.get("services", {}).items()):
        ref = config.get("image")
        if not ref or ref in app_refs:
            continue
        try:
            actual = image_id(ref)
        except subprocess.CalledProcessError as exc:
            raise SystemExit(f"effective infrastructure image unavailable: {service}") from exc
        infra.append({"service": service, "reference": ref, "imageId": actual})
    Path(output_path).write_text(json.dumps({"baselineRelease": manifest["releaseVersion"], "applicationImages": app_inventory, "infrastructureImages": infra}, indent=2) + "\n")


if __name__ == "__main__":
    main()
