#!/usr/bin/env python3
"""Create the private Redis ACL file used by the production rate limiter."""

import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path


RATE_LIMIT_KEY_PATTERN = "~streaming:playback:rate:v1:*"
PLAYBACK_TELEMETRY_KEY_PATTERN = "~streaming:playback:telemetry:v1:*"
RATE_LIMIT_COMMANDS = {
    "+eval", "+evalsha", "+time", "+hmget", "+hset", "+pexpire", "+ping",
}
PLAYBACK_TELEMETRY_COMMANDS = {
    "+hexists", "+hlen", "+hgetall", "+hdel", "+del",
}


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


def upgrade_existing_acl(env_path: Path, backup_path: Path, acl_override: Path | None = None) -> bool:
    """Add only PlaybackDeliveryTracker access to the existing app principal.

    The ACL file is bind-mounted into Redis as a single file. Updating the
    existing inode keeps that mount pointed at the new content; replacing the
    path atomically would leave the running container mounted to the old inode.
    Redis must still reload the ACL after the file has been updated.
    """
    values = read_env(env_path)
    app = values.get("PLAYBACK_RATE_LIMIT_REDIS_PASSWORD", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", app) or len(set(app)) < 12:
        raise ValueError("rate limiter password does not meet the production policy")
    acl_name = str(acl_override) if acl_override is not None else values.get("STREAMING_REDIS_ACL_FILE", "")
    if not acl_name:
        raise ValueError("STREAMING_REDIS_ACL_FILE is required for an existing ACL upgrade")
    acl_path = Path(acl_name)
    info = acl_path.lstat()
    if not stat.S_ISREG(info.st_mode) or acl_path.is_symlink():
        raise ValueError("existing ACL must be a regular non-symlink file")

    text = acl_path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    default_indexes = [index for index, line in enumerate(lines)
                       if line.split()[:2] == ["user", "default"]]
    if len(default_indexes) != 1:
        raise ValueError("existing ACL must contain exactly one default application principal")

    index = default_indexes[0]
    tokens = lines[index].split()
    if len(tokens) < 3 or tokens[2] != "on":
        raise ValueError("existing default application principal must be enabled")
    app_hash = "#" + hashlib.sha256(app.encode()).hexdigest()
    if app_hash not in tokens:
        raise ValueError("existing default principal hash does not match the current app password")

    key_patterns = {token for token in tokens if token.startswith("~")}
    allowed_patterns = {RATE_LIMIT_KEY_PATTERN, PLAYBACK_TELEMETRY_KEY_PATTERN}
    if RATE_LIMIT_KEY_PATTERN not in key_patterns or not key_patterns.issubset(allowed_patterns):
        raise ValueError("existing default principal has an unexpected Redis key namespace")

    commands = {token for token in tokens if token.startswith(("+", "-"))}
    expected_commands = RATE_LIMIT_COMMANDS | PLAYBACK_TELEMETRY_COMMANDS
    if not RATE_LIMIT_COMMANDS.issubset(commands) or not commands.issubset(expected_commands):
        raise ValueError("existing default principal has unexpected or incomplete command permissions")

    additions = [command for command in sorted(PLAYBACK_TELEMETRY_COMMANDS) if command not in commands]
    if PLAYBACK_TELEMETRY_KEY_PATTERN not in key_patterns:
        additions.insert(0, PLAYBACK_TELEMETRY_KEY_PATTERN)
    if not additions:
        return False

    if backup_path.resolve() == acl_path.resolve() or backup_path.exists() or backup_path.is_symlink():
        raise ValueError("ACL backup path must be a new file distinct from the active ACL")
    backup_fd = os.open(backup_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                        getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(backup_fd, "wb") as backup:
        backup.write(text.encode("utf-8"))
        backup.flush()
        os.fsync(backup.fileno())

    newline = "\n" if lines[index].endswith("\n") else ""
    lines[index] = lines[index].rstrip("\r\n") + " " + " ".join(additions) + newline
    updated = "".join(lines).encode("utf-8")

    fd = os.open(acl_path, os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        current = os.fstat(fd)
        if not stat.S_ISREG(current.st_mode) or (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
            raise ValueError("existing ACL changed during validation")
        os.ftruncate(fd, 0)
        with os.fdopen(fd, "wb", closefd=False) as stream:
            stream.write(updated)
            stream.flush()
            os.fsync(stream.fileno())
    finally:
        os.close(fd)
    return True


def main() -> None:
    if len(sys.argv) == 5 and sys.argv[1:3] == ["--upgrade-existing", "--backup"]:
        changed = upgrade_existing_acl(Path(sys.argv[4]), Path(sys.argv[3]))
        print("Playback telemetry ACL permissions added to the existing app principal."
              if changed else "Playback telemetry ACL permissions are already present.")
        return
    if (len(sys.argv) == 7 and sys.argv[1:3] == ["--upgrade-existing", "--backup"]
            and sys.argv[4] == "--acl-file"):
        changed = upgrade_existing_acl(Path(sys.argv[6]), Path(sys.argv[3]), Path(sys.argv[5]))
        print("Playback telemetry ACL permissions added to the existing app principal."
              if changed else "Playback telemetry ACL permissions are already present.")
        return
    if len(sys.argv) != 4:
        raise SystemExit("usage: generate-streaming-redis-acl.py ENV_FILE OUTPUT_ACL_FILE EXPORTER_PASSWORDS_JSON | --upgrade-existing --backup BACKUP_FILE [--acl-file ACL_FILE] ENV_FILE")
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
