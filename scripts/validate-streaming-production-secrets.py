#!/usr/bin/env python3
"""Validate a production Streaming Compose env file without displaying values."""

import base64
import binascii
import os
import re
import stat
import sys
from pathlib import Path


REQUIRED = {
    "STREAMING_DB_ADMIN_PASSWORD",
    "STREAMING_IDENTITY_RUNTIME_PASSWORD",
    "STREAMING_IDENTITY_MIGRATOR_PASSWORD",
    "STREAMING_CAMERA_RUNTIME_PASSWORD",
    "STREAMING_CAMERA_MIGRATOR_PASSWORD",
    "STREAMING_STREAM_RUNTIME_PASSWORD",
    "STREAMING_STREAM_MIGRATOR_PASSWORD",
    "STREAMING_WEBSOCKET_RUNTIME_PASSWORD",
    "KEYCLOAK_DB_PASSWORD",
    "KEYCLOAK_ADMIN_PASSWORD",
    "PLAYBACK_RATE_LIMIT_REDIS_PASSWORD",
    "VIDEO_INGEST_AGENT_TOKEN",
    "STREAMING_KAFKA_ADMIN_PASSWORD",
    "STREAMING_KAFKA_CAMERA_SERVICE_PASSWORD",
    "STREAMING_KAFKA_STREAM_SERVICE_PASSWORD",
    "STREAMING_KAFKA_WEBSOCKET_SERVICE_PASSWORD",
    "STREAMING_KAFKA_DLT_OPERATOR_PASSWORD",
    "STREAMING_MEDIA_PUBLISH_PASSWORD",
    "STREAMING_MEDIA_READ_PASSWORD",
    "BROADCAST_MANAGEMENT_TOKEN",
    "BROADCAST_PLAYBACK_SECRET",
}
BASE64_KEYS = {
    "CAMERA_CREDENTIALS_KEY",
    "STREAMING_INTERNAL_JWT_SECRET",
    "STREAMING_MEDIA_CREDENTIAL_ENCRYPTION_KEY",
}


def fail(message: str) -> None:
    print(f"production secret validation failed: {message}", file=sys.stderr)
    raise SystemExit(1)


def main() -> None:
    if len(sys.argv) != 2:
        fail("usage: validate-streaming-production-secrets.py ENV_FILE")
    path = Path(sys.argv[1])
    try:
        info = path.lstat()
    except OSError:
        fail("environment file is unavailable")
    if not stat.S_ISREG(info.st_mode) or path.is_symlink():
        fail("environment file must be a regular, non-symlink file")
    if info.st_uid not in {0, os.getuid()}:
        fail("environment file must be owned by root or the deployment user")
    if stat.S_IMODE(info.st_mode) & 0o077:
        fail("environment file must not grant group or other access (use mode 0600)")

    values: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        fail("environment file cannot be read as UTF-8")
    for number, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "=" not in line:
            fail(f"invalid environment entry on line {number}")
        key, value = line.split("=", 1)
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", key) or key in values:
            fail(f"invalid or duplicate variable name on line {number}")
        if not value or value != value.strip() or "\n" in value or "\r" in value:
            fail(f"empty or whitespace-padded value for {key}")
        values[key] = value

    missing = sorted((REQUIRED | BASE64_KEYS) - values.keys())
    if missing:
        fail("missing required variables: " + ", ".join(missing))

    for key in REQUIRED:
        value = values[key]
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", value):
            fail(f"{key} must be 32–128 URL-safe random characters")
        if len(set(value)) < 12 or any(word in value.lower() for word in
                                       ("password", "default", "synthetic", "example", "local", "secret", "changeme")):
            fail(f"{key} does not meet the production random-value policy")

    required_values = [values[key] for key in REQUIRED]
    if len(required_values) != len(set(required_values)):
        fail("required credential values must be unique")

    decoded_keys = []
    for key in BASE64_KEYS:
        try:
            decoded = base64.b64decode(values[key], validate=True)
        except (ValueError, binascii.Error):
            fail(f"{key} must be canonical Base64 for 32 random bytes")
        if (len(decoded) != 32 or len(set(decoded)) < 12
                or base64.b64encode(decoded).decode("ascii") != values[key]):
            fail(f"{key} must be canonical Base64 for 32 random bytes")
        decoded_keys.append(decoded)
    if len(decoded_keys) != len(set(decoded_keys)):
        fail("encryption key values must be unique")

    print(f"production secret validation passed ({len(REQUIRED | BASE64_KEYS)} required secrets; values hidden)")


if __name__ == "__main__":
    main()
