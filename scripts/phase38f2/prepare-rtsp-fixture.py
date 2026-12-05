#!/usr/bin/env python3
"""Idempotently grant the private F.2 synthetic publisher scoped RTSP access."""

from __future__ import annotations

import argparse
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path


MARKER = "# phase38f2 synthetic publisher: publish only to /live"
RULE = """  - user: any
    pass:
    ips: []
    permissions:
      - action: publish
        path: live
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("/home/tatarino/.local/share/phase38f1/source-mediamtx.yml"),
    )
    args = parser.parse_args()
    config = args.config
    if config.is_symlink() or not config.is_file():
        parser.error("fixture config must be an existing regular file, not a symlink")

    original = config.read_text()
    if MARKER in original:
        print("PASS: scoped F.2 publisher rule already present")
        return 0

    anchor = "paths:\n"
    if original.count(anchor) != 1 or "authInternalUsers:" not in original:
        parser.error("unexpected synthetic MediaMTX config shape; refusing modification")

    backup = config.with_name(
        f"{config.name}.phase38f2-before-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.bak"
    )
    fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write(original)
        stream.flush()
        os.fsync(stream.fileno())

    updated = original.replace(anchor, f"{MARKER}\n{RULE}\n{anchor}", 1)
    mode = config.stat().st_mode & 0o777
    temp_fd, temp_name = tempfile.mkstemp(prefix=f".{config.name}.", dir=config.parent)
    try:
        with os.fdopen(temp_fd, "w") as stream:
            stream.write(updated)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp_name, mode)
        os.replace(temp_name, config)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)

    print(f"PASS: scoped F.2 publisher rule added; protected backup={backup.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
