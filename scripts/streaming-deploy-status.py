#!/usr/bin/env python3
"""Print a secret-free Compose deployment status report."""

import json
import subprocess
import sys

CORE_SERVICES = {
    "streaming-postgres", "keycloak-postgres", "keycloak", "kafka",
    "playback-rate-limiter", "mediamtx", "video-ingest-agent", "identity-service",
    "camera-service", "stream-service", "websocket-service", "camera-gateway", "broadcast-player",
}
MONITORING_SERVICES = {
    "prometheus", "alertmanager", "kafka-exporter", "streaming-postgres-exporter",
    "keycloak-postgres-exporter", "redis-exporter", "blackbox-exporter", "node-exporter",
    "grafana", "cadvisor",
}
MONITORING_HEALTH_SERVICES = {"grafana", "cadvisor"}


def monitoring_enabled(compose_args: list[str]) -> bool:
    for index, argument in enumerate(compose_args):
        if argument == "--profile" and index + 1 < len(compose_args):
            if compose_args[index + 1] == "monitoring":
                return True
        if argument == "--profile=monitoring":
            return True
    return False


def unhealthy_monitoring_services(rows: list[dict], enabled: bool) -> list[str]:
    if not enabled:
        return []
    return sorted(
        row.get("Service") for row in rows
        if row.get("Service") in MONITORING_HEALTH_SERVICES and row.get("Health") != "healthy"
    )


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: streaming-deploy-status.py COMPOSE_ARGUMENT...", file=sys.stderr)
        return 2
    result = subprocess.run(["docker", "compose", *sys.argv[1:], "ps", "--format", "json"],
                            check=False, capture_output=True, text=True)
    if result.returncode:
        print("compose status query failed", file=sys.stderr)
        return result.returncode
    rows = []
    try:
        payload = json.loads(result.stdout)
        source_rows = payload if isinstance(payload, list) else [payload]
        for row in source_rows:
            if not isinstance(row, dict):
                raise ValueError("Compose status row is not an object")
            rows.append({key: row.get(key) for key in ("Service", "State", "Health", "ExitCode")})
    except json.JSONDecodeError:
        try:
            for line in result.stdout.splitlines():
                if line.strip():
                    row = json.loads(line)
                    rows.append({key: row.get(key) for key in ("Service", "State", "Health", "ExitCode")})
        except (json.JSONDecodeError, AttributeError, ValueError):
            print("compose returned an invalid status response", file=sys.stderr)
            return 1
    except (AttributeError, ValueError):
        print("compose returned an invalid status response", file=sys.stderr)
        return 1
    is_monitoring_enabled = monitoring_enabled(sys.argv[1:])
    expected = CORE_SERVICES | (MONITORING_SERVICES if is_monitoring_enabled else set())
    actual = {row.get("Service") for row in rows}
    missing = sorted(expected - actual)
    unhealthy_monitoring = unhealthy_monitoring_services(rows, is_monitoring_enabled)
    print(json.dumps({"services": rows, "missingServices": missing,
                      "unhealthyMonitoringServices": unhealthy_monitoring}, sort_keys=True))
    if expected - actual or any(row.get("State") != "running" or
                       row.get("Health") not in (None, "", "healthy") for row in rows) or unhealthy_monitoring:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
