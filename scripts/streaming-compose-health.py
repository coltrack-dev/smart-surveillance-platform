#!/usr/bin/env python3
"""Return one Compose service health state without printing command config."""

import json
import subprocess
import sys


def run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, check=False, capture_output=True, text=True)


def main() -> int:
    if len(sys.argv) < 3:
        print("usage: streaming-compose-health.py SERVICE COMPOSE_ARGUMENT...", file=sys.stderr)
        return 2
    service, *compose_args = sys.argv[1:]
    listed = run(["docker", "compose", *compose_args, "ps", "--quiet", service])
    if listed.returncode or not listed.stdout.strip():
        print(json.dumps({"service": service, "state": "missing"}))
        return 1
    inspected = run(["docker", "inspect", "--format", "{{json .State}}", listed.stdout.splitlines()[0].strip()])
    if inspected.returncode:
        print(json.dumps({"service": service, "state": "unavailable"}))
        return 1
    try:
        state = json.loads(inspected.stdout)
    except json.JSONDecodeError:
        print(json.dumps({"service": service, "state": "invalid"}))
        return 1
    result = {"service": service, "state": state.get("Status"),
              "health": (state.get("Health") or {}).get("Status"),
              "oomKilled": state.get("OOMKilled", False)}
    print(json.dumps(result, sort_keys=True))
    return 0 if result["state"] == "running" and result["health"] in (None, "healthy") else 1


if __name__ == "__main__":
    raise SystemExit(main())
