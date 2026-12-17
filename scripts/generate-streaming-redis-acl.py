#!/usr/bin/env python3
"""Create the private Redis ACL file used by the production rate limiter."""

import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path


def read_env(path: Path) -> dict[str, str]:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.is_symlink() or stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError("environment file must be a regular mode-0600 file")
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key] = value
    return values


def main() -> None:
    if len(sys.argv) != 4:
        raise SystemExit("usage: generate-streaming-redis-acl.py ENV_FILE OUTPUT_ACL_FILE EXPORTER_PASSWORDS_JSON")
    values = read_env(Path(sys.argv[1]))
    app = values.get("PLAYBACK_RATE_LIMIT_REDIS_PASSWORD", "")
    monitor = values.get("STREAMING_REDIS_MONITOR_PASSWORD", "")
    for name, value in (("rate limiter", app), ("monitor", monitor)):
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", value) or len(set(value)) < 12:
            raise ValueError(f"{name} password does not meet the production policy")
    if app == monitor:
        raise ValueError("Redis application and monitor passwords must differ")

    lines = [
        "# Generated from the protected deployment environment. Hashes only.",
        "user default on #" + hashlib.sha256(app.encode()).hexdigest()
        + " ~streaming:playback:rate:v1:* ~streaming:playback:telemetry:v1:*"
        + " +eval +evalsha +time +hmget +hset +pexpire +ping +hexists +hlen +hgetall +hdel +del",
        "user streaming_metrics on #" + hashlib.sha256(monitor.encode()).hexdigest()
        + " +ping +info +client|setinfo +client|setname +command|info +config|get",
    ]
    output = Path(sys.argv[2])
    if output.exists() and output.is_symlink():
        raise ValueError("refusing to replace a symlink")
    temporary = output.with_name(output.name + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")
    os.replace(temporary, output)
    # Compose's file-backed secrets are bind mounts, so the non-root Redis
    # process needs read bits. The protected parent directory prevents other
    # host users from traversing to this hash-only ACL file.
    os.chmod(output, 0o444)
    exporter_passwords = Path(sys.argv[3])
    if exporter_passwords.exists() and exporter_passwords.is_symlink():
        raise ValueError("refusing to replace a symlink")
    exporter_temporary = exporter_passwords.with_name(exporter_passwords.name + ".tmp")
    exporter_fd = os.open(exporter_temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(exporter_fd, "w", encoding="utf-8") as stream:
        json.dump({"redis://streaming_metrics@playback-rate-limiter:6379": monitor}, stream)
        stream.write("\n")
    os.replace(exporter_temporary, exporter_passwords)
    os.chmod(exporter_passwords, 0o444)
    print("Redis ACL generated with hashed credentials and scoped limiter, playback telemetry, and metrics commands.")


if __name__ == "__main__":
    main()
