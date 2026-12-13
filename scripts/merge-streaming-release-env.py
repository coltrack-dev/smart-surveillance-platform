#!/usr/bin/env python3
"""Create a private Compose env combining deployment secrets and release digests."""

import os
import re
import stat
import sys
from pathlib import Path

IMAGE_KEYS = {
    "STREAMING_PRODUCTION_AGENT_IMAGE",
    "STREAMING_PRODUCTION_CAMERA_IMAGE",
    "STREAMING_PRODUCTION_GATEWAY_IMAGE",
    "STREAMING_PRODUCTION_IDENTITY_IMAGE",
    "STREAMING_PRODUCTION_PLAYER_IMAGE",
    "STREAMING_PRODUCTION_STREAM_IMAGE",
    "STREAMING_PRODUCTION_WEBSOCKET_IMAGE",
}
GATEWAY_IMAGE_KEYS = {"EXTERNAL_GATEWAY_IMAGE", "GATEWAY_AGENT_IMAGE", "GATEWAY_ADMIN_IMAGE"}


def read_env(path: Path, *, private: bool) -> dict[str, str]:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.is_symlink():
        raise ValueError("environment input must be a regular non-symlink file")
    if private and stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError("production secrets file must not grant group or other access")
    values: dict[str, str] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        value = line.strip()
        if not value or value.startswith("#"):
            continue
        key, separator, item = value.partition("=")
        if not separator or not re.fullmatch(r"[A-Z][A-Z0-9_]*", key) or key in values:
            raise ValueError(f"malformed or duplicate environment entry at line {number}")
        values[key] = item
    return values


def main() -> int:
    if len(sys.argv) not in (4, 5) or (len(sys.argv) == 5 and sys.argv[4] != "--local"):
        print("usage: merge-streaming-release-env.py SECRET_ENV RELEASE_IMAGES OUTPUT [--local]", file=sys.stderr)
        return 2
    try:
        base_path, release_path, output = map(Path, sys.argv[1:4])
        local = len(sys.argv) == 5
        base = read_env(base_path, private=True)
        release = read_env(release_path, private=True)
        if set(release) not in (IMAGE_KEYS, IMAGE_KEYS | GATEWAY_IMAGE_KEYS):
            raise ValueError("release environment must contain one complete supported image generation")
        for key, reference in release.items():
            valid = (re.fullmatch(r"surveillance/(?:streaming-[a-z-]+|external-gateway|gateway-agent|gateway-admin):[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", reference)
                     if local else re.fullmatch(r"[^\s@]+@sha256:[0-9a-f]{64}", reference))
            if not valid:
                raise ValueError("release environment contains a mutable or malformed image reference")
            base[key] = reference
        content = "".join(f"{key}={base[key]}\n" for key in sorted(base))
        created = not (output.exists() or output.is_symlink())
        if output.exists() or output.is_symlink():
            if output.is_symlink() or not output.is_file():
                raise ValueError("refusing to replace a non-regular output")
            if output.read_text(encoding="utf-8") != content:
                raise ValueError("this release version already has a different rendered environment")
            if stat.S_IMODE(output.stat().st_mode) != 0o600:
                raise ValueError("existing rendered environment is not mode 0600")
        else:
            fd = os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(content)
        os.chmod(output, 0o600)
        print("private Compose environment created" if created else "private Compose environment unchanged")
        return 0
    except (OSError, UnicodeError, ValueError) as error:
        print(f"release environment render failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
