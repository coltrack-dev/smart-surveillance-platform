#!/usr/bin/env python3
"""Stop only monitoring containers belonging to one existing Compose project."""

import json
import subprocess
import sys


MONITORING_SERVICES = (
    "prometheus", "alertmanager", "kafka-exporter", "streaming-postgres-exporter",
    "keycloak-postgres-exporter", "redis-exporter", "blackbox-exporter", "node-exporter",
    "grafana", "cadvisor",
)


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, check=False, capture_output=True, text=True)


def stop_services(project: str) -> list[str]:
    container_ids = []
    stopped_services = []
    for service in MONITORING_SERVICES:
        result = run([
            "docker", "ps", "--quiet", "--filter", f"label=com.docker.compose.project={project}",
            "--filter", f"label=com.docker.compose.service={service}",
        ])
        if result.returncode:
            raise RuntimeError("unable to inspect the selected Compose project")
        ids = result.stdout.split()
        if ids:
            container_ids.extend(ids)
            stopped_services.append(service)
    if container_ids:
        result = run(["docker", "stop", "--time", "10", *container_ids])
        if result.returncode:
            raise RuntimeError("unable to stop the selected monitoring containers")
    return stopped_services


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: stop-streaming-monitoring.py PROJECT_NAME", file=sys.stderr)
        return 2
    try:
        stopped = stop_services(sys.argv[1])
    except (OSError, RuntimeError) as error:
        print(f"monitoring stop failed: {error}", file=sys.stderr)
        return 1
    print(json.dumps({"stoppedServices": stopped, "stoppedCount": len(stopped)}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
