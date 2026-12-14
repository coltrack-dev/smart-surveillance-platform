#!/usr/bin/env python3
"""Normalize non-secret runtime settings in the isolated Phase 4.2B env."""

import os
import stat
import sys
from pathlib import Path


VALUES = {
    "BROADCAST_PLAYBACK_TTL": "PT10M",
    "BROADCAST_VIEWER_SESSION_TTL": "PT90S",
    "BROADCAST_RATE_LIMIT_PER_MINUTE": "300",
    "IDENTITY_QUOTAS_DEFAULT_PLAN": "PRO",
    "STREAM_INGEST_AGENT_SCOPED_PUBLISH_RTSP_BASE_URL": "rtsp://mediamtx:8554",
    "CAMERA_JAVA_OPTS": "-XX:MaxRAMPercentage=70 -XX:+ExitOnOutOfMemoryError",
    "STREAM_JAVA_OPTS": "-XX:MaxRAMPercentage=70 -XX:+ExitOnOutOfMemoryError",
    "IDENTITY_JAVA_OPTS": "-XX:MaxRAMPercentage=70 -XX:+ExitOnOutOfMemoryError",
    "WEBSOCKET_JAVA_OPTS": "-XX:MaxRAMPercentage=70 -XX:+ExitOnOutOfMemoryError",
    "GATEWAY_JAVA_OPTS": "-XX:MaxRAMPercentage=70 -XX:+ExitOnOutOfMemoryError",
}


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: normalize-phase426b-customer-env.py ENV_FILE", file=sys.stderr)
        return 2
    path = Path(sys.argv[1])
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.is_symlink() or stat.S_IMODE(info.st_mode) != 0o600:
        raise ValueError("environment must be a regular mode-0600 file")
    rows = path.read_text(encoding="utf-8").splitlines()
    entries = {}
    for row in rows:
        if row and "=" in row:
            key, value = row.split("=", 1)
            if key in entries:
                raise ValueError("duplicate environment key")
            entries[key] = value
    missing = set(VALUES) - entries.keys()
    if missing:
        raise ValueError("required runtime settings are missing: " + ", ".join(sorted(missing)))
    entries.update(VALUES)
    content = "".join(f"{key}={entries[key]}\n" for key in sorted(entries))
    temporary = path.with_name(path.name + ".phase426b-tmp")
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as target:
        target.write(content)
        target.flush()
        os.fsync(target.fileno())
    os.replace(temporary, path)
    os.chmod(path, 0o600)
    print(f"normalized {len(VALUES)} non-secret staging settings; credentials preserved")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
