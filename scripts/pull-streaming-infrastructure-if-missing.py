#!/usr/bin/env python3
"""Pull only missing infrastructure images for a local Compose release."""

import json
import subprocess
import sys

ALLOWED = {
    "streaming-postgres", "keycloak-postgres", "kafka",
    "playback-rate-limiter", "mediamtx", "keycloak",
}


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, check=False, capture_output=True, text=True)


def main() -> int:
    if len(sys.argv) < 3 or sys.argv[1] != "--":
        print("usage: pull-streaming-infrastructure-if-missing.py -- COMPOSE_ARGS...", file=sys.stderr)
        return 2
    compose = sys.argv[2:]
    try:
        config_result = run(["docker", "compose", *compose, "config", "--format", "json"])
        if config_result.returncode:
            raise ValueError("Compose configuration validation failed")
        services = json.loads(config_result.stdout).get("services", {})
        missing = []
        for name in sorted(ALLOWED):
            if name not in services:
                raise ValueError("a required infrastructure service is absent")
            image = services[name].get("image")
            if not isinstance(image, str) or not image:
                raise ValueError("an infrastructure image reference is missing")
            inspected = run(["docker", "image", "inspect", image])
            if inspected.returncode:
                missing.append(name)
        if missing:
            pull = run(["docker", "compose", *compose, "pull", *missing])
            if pull.returncode:
                raise ValueError("pulling a missing infrastructure image failed")
        print(json.dumps({"result": "PASS", "pulledInfrastructureServices": missing,
                          "alreadyPresent": len(ALLOWED) - len(missing)}))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"infrastructure image preflight failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
