#!/usr/bin/env python3
"""Run a Compose command and emit bounded diagnostics with known secrets removed."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any


SECRET_KEY = re.compile(r"password|passwd|secret|token|credential|private.?key|api.?key", re.I)
URL_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^\s/@]+@")
BEARER = re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9._~+/=-]+")
JWT = re.compile(r"\b[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
KEY_VALUE = re.compile(
    r"(?i)\b(password|passwd|secret|token|credential|api[_-]?key)\b(\s*[:=]\s*)[^\s,;]+"
)
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def collect_sensitive_values(value: Any, sensitive_context: bool = False) -> set[str]:
    values: set[str] = set()
    if isinstance(value, dict):
        for key, child in value.items():
            values.update(collect_sensitive_values(child, sensitive_context or bool(SECRET_KEY.search(str(key)))))
    elif isinstance(value, list):
        for child in value:
            values.update(collect_sensitive_values(child, sensitive_context))
    elif sensitive_context and isinstance(value, str) and len(value) >= 4:
        values.add(value)
    return values


def secrets_from_file(path: Path) -> set[str]:
    try:
        content = path.read_text()
    except (OSError, UnicodeError):
        return set()
    if path.suffix.lower() == ".json":
        try:
            return collect_sensitive_values(json.loads(content))
        except json.JSONDecodeError:
            return set()
    values: set[str] = set()
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, raw = line.split("=", 1)
        if SECRET_KEY.search(key):
            secret = raw.strip().strip("'\"")
            if len(secret) >= 4:
                values.add(secret)
    return values


def redact(text: str, secrets: set[str]) -> str:
    result = text
    for secret in sorted(secrets, key=len, reverse=True):
        result = result.replace(secret, "[REDACTED]")
    result = URL_USERINFO.sub(r"\1[REDACTED]@", result)
    result = BEARER.sub(r"\1[REDACTED]", result)
    result = JWT.sub("[REDACTED_JWT]", result)
    result = KEY_VALUE.sub(r"\1\2[REDACTED]", result)
    result = ANSI.sub("", result)
    return " ".join(result.split())[:800]


def classify(text: str) -> str:
    value = text.lower()
    categories = (
        ("docker-daemon-unavailable", ("cannot connect to the docker daemon", "error during connect")),
        ("docker-request-timeout", ("context deadline exceeded", "request canceled", "timed out")),
        ("local-image-unavailable", ("no such image", "image not found", "pull access denied")),
        ("storage-exhausted", ("no space left on device", "disk quota exceeded")),
        ("port-conflict", ("port is already allocated", "address already in use")),
        ("mount-configuration", ("invalid mount config", "mounts denied")),
        ("permission-denied", ("permission denied", "operation not permitted")),
        ("compose-configuration", ("error while interpolating", "yaml:", "invalid compose")),
        ("containerd-shim-start", ("failed to create shim task", "shim task")),
        ("oci-runtime-start", ("oci runtime create failed", "runc create failed")),
        ("container-start-failure", ("failed to start", "error starting userland proxy")),
    )
    for category, needles in categories:
        if any(needle in value for needle in needles):
            return category
    return "unclassified"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--secret-file", action="append", default=[], type=Path)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("a command is required after --")

    result = subprocess.run(command, capture_output=True, text=True, check=False)
    known_secrets: set[str] = set()
    for path in args.secret_file:
        known_secrets.update(secrets_from_file(path))
    safe_stderr = redact(result.stderr, known_secrets)
    safe_stdout = redact(result.stdout, known_secrets)
    diagnostic = safe_stderr or safe_stdout
    output = {
        "exitCode": result.returncode,
        "diagnosticClass": classify(diagnostic),
        "diagnosticSha256": hashlib.sha256((result.stderr + "\n" + result.stdout).encode()).hexdigest(),
        "diagnostic": diagnostic,
        "changed": bool(re.search(r"\b(Created|Recreated|Started)\b", safe_stdout + "\n" + safe_stderr)),
    }
    print(json.dumps(output, separators=(",", ":")))
    # The Ansible caller evaluates exitCode from this bounded, sanitized JSON.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
