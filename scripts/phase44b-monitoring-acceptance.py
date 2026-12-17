#!/usr/bin/env python3
"""Reconcile and verify only the isolated Phase 4.4B monitoring project."""

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PROJECT = "phase44b-monitoring-smoke"
HARNESS = Path("/tmp/phase44b-monitoring-smoke")
SERVICES = ("prometheus", "grafana", "node-exporter", "cadvisor")
CHECK_NAMES = (
    "compose_config", "project_reconcile", "prometheus_rejects_anonymous", "prometheus_basic_auth",
    "scrape_targets", "prometheus_api_reachable", "host_interfaces", "host_metrics", "cadvisor_container_metrics",
    "container_identification", "cadvisor_optional_metrics", "grafana_health_api",
    "grafana_prometheus_datasource", "default_home_dashboard", "provisioned_dashboards",
    "dashboard_defaults", "service_availability", "loopback_only_or_unpublished",
    "grafana_runtime_uid_472", "resource_window_600s", "tsdb_storage_and_ingest",
)
DASHBOARDS = {
    "streaming-platform-overview": ROOT / "deploy/monitoring/grafana/dashboards/overview/platform-overview.json",
    "streaming-infra": ROOT / "deploy/monitoring/grafana/dashboards/infrastructure/streaming-infrastructure.json",
    "streaming-containers": ROOT / "deploy/monitoring/grafana/dashboards/containers/streaming-containers.json",
}
PROM_URL = "http://127.0.0.1:29090"
GRAFANA_URL = "http://127.0.0.1:23000"


def run(args, timeout=30):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)


def safe_status(result):
    return {"returncode": result.returncode, "diagnostic": "suppressed" if result.returncode else ""}


def byte_value(value):
    match = re.fullmatch(r"\s*([0-9.]+)\s*(B|kB|MB|GB|TB|KiB|MiB|GiB|TiB)?\s*", value)
    if not match:
        return None
    factors = {"B": 1, "kB": 1000, "MB": 1000**2, "GB": 1000**3, "TB": 1000**4,
               "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3, "TiB": 1024**4}
    return float(match.group(1)) * factors[match.group(2) or "B"]


def pair_value(value):
    left, right = (part.strip() for part in value.split("/", 1))
    return byte_value(left), byte_value(right)


def compose_args():
    return ["docker", "compose", "--project-name", PROJECT, "--env-file", str(HARNESS / "monitoring.env"),
            "--file", str(ROOT / "docker-compose.streaming.yml"),
            "--file", str(ROOT / "docker-compose.streaming.production.yml"),
            "--file", str(ROOT / "docker-compose.streaming.monitoring.yml"),
            "--file", str(HARNESS / "compose.smoke.yml"), "--profile", "monitoring"]


def http_json(url, username=None, password=None, timeout=10):
    headers = {"Accept": "application/json"}
    if username is not None:
        token = base64.b64encode(f"{username}:{password}".encode()).decode()
        headers["Authorization"] = "Basic " + token
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            return response.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as error:
        return error.code, {}
    except (urllib.error.URLError, TimeoutError, OSError):
        return -1, {}


def prometheus_query(query, password):
    url = PROM_URL + "/api/v1/query?" + urllib.parse.urlencode({"query": query})
    status, body = http_json(url, "operator", password)
    if status != 200 or body.get("status") != "success":
        return status, []
    return status, body.get("data", {}).get("result", [])


def inspect_health(compose):
    result = run(compose + ["ps", "-q", *SERVICES])
    if result.returncode:
        return {"status": "BLOCKED", "reason": "Compose project query failed"}, {}
    ids = [item for item in result.stdout.splitlines() if item]
    if len(ids) != len(SERVICES):
        return {"status": "FAIL", "reason": "Expected four project service containers"}, {}
    inspected = run(["docker", "inspect", *ids])
    if inspected.returncode:
        return {"status": "BLOCKED", "reason": "Project container inspection failed"}, {}
    records = json.loads(inspected.stdout)
    by_service = {}
    for record in records:
        labels = record.get("Config", {}).get("Labels") or {}
        service = labels.get("com.docker.compose.service")
        if labels.get("com.docker.compose.project") != PROJECT or service not in SERVICES:
            continue
        state = record.get("State", {})
        health = state.get("Health", {}).get("Status", "none")
        user = record.get("Config", {}).get("User", "")
        ports = record.get("NetworkSettings", {}).get("Ports") or {}
        published = [binding for bindings in ports.values() if bindings for binding in bindings]
        by_service[service] = {"state": state.get("Status"), "health": health, "configured_user": user,
                               "published_host_ips": sorted({item.get("HostIp", "") for item in published})}
    if set(by_service) != set(SERVICES):
        return {"status": "FAIL", "reason": "Container labels did not match the isolated project"}, by_service
    unhealthy = [s for s, v in by_service.items()
                 if v["state"] != "running" or (s != "node-exporter" and v["health"] != "healthy")]
    return {"status": "PASS" if not unhealthy else "FAIL", "unhealthy": unhealthy}, by_service


def collect_resource_sample(compose):
    result = run(compose + ["ps", "-q", *SERVICES])
    ids = [value for value in result.stdout.splitlines() if value]
    if result.returncode or len(ids) != len(SERVICES):
        raise RuntimeError("Unable to enumerate isolated monitoring containers")
    sample = run(["docker", "stats", "--no-stream", "--format", "{{json .}}", *ids], timeout=30)
    if sample.returncode:
        raise RuntimeError("Project-scoped docker stats failed")
    rows = {}
    for line in sample.stdout.splitlines():
        row = json.loads(line)
        name = row.get("Name", "")
        service = next((s for s in SERVICES if name.endswith("-" + s + "-1") or name.endswith("_" + s + "_1")), None)
        if service is None:
            continue
        cpu = float(row.get("CPUPerc", "0%").rstrip("%"))
        memory, limit = pair_value(row.get("MemUsage", "0B / 0B"))
        rx, tx = pair_value(row.get("NetIO", "0B / 0B"))
        read, write = pair_value(row.get("BlockIO", "0B / 0B"))
        rows[service] = {"cpu_percent": cpu, "memory_bytes": memory, "memory_limit_bytes": limit,
                         "network_rx_bytes": rx, "network_tx_bytes": tx,
                         "block_read_bytes": read, "block_write_bytes": write,
                         "pids": int(row.get("PIDs", "0"))}
    if set(rows) != set(SERVICES):
        raise RuntimeError("Docker stats did not contain all four project services")
    return rows


def summarize_resources(samples):
    summary = {}
    for service in SERVICES:
        rows = [sample["services"][service] for sample in samples]
        item = {}
        for key in ("cpu_percent", "memory_bytes", "pids"):
            values = [row[key] for row in rows]
            item[key] = {"average": sum(values) / len(values), "maximum": max(values)}
        for key in ("network_rx_bytes", "network_tx_bytes", "block_read_bytes", "block_write_bytes"):
            values = [row[key] for row in rows]
            deltas = [values[i] - values[i - 1] for i in range(1, len(values))]
            item[key] = {"total_delta": values[-1] - values[0],
                         "average_interval_delta": sum(deltas) / len(deltas) if deltas else 0,
                         "maximum_interval_delta": max(deltas) if deltas else 0}
        summary[service] = item
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reconcile", action="store_true", help="reconcile only the four existing project services")
    parser.add_argument("--duration-seconds", type=int, default=600)
    parser.add_argument("--interval-seconds", type=int, default=15)
    args = parser.parse_args()
    if args.duration_seconds < 600 or args.interval_seconds <= 0:
        print(json.dumps({"overall": "FAIL", "reason": "duration must be >=600s and interval >0"}))
        return 2

    os.umask(0o077)
    compose = compose_args()
    report = {"project": PROJECT, "checks": {name: "NOT RUN" for name in CHECK_NAMES},
              "services": {}, "resource_samples": 0}
    if not all(path.is_file() for path in (HARNESS / "monitoring.env", HARNESS / "compose.smoke.yml")):
        report["overall"] = "BLOCKED"
        report["reason"] = "Isolated harness inputs are unavailable"
        print(json.dumps(report, sort_keys=True))
        return 2

    config = run(compose + ["config", "--quiet"])
    report["checks"]["compose_config"] = "PASS" if config.returncode == 0 else "FAIL"
    if config.returncode:
        report["overall"] = "FAIL"
        report["reason"] = "Quiet Compose validation failed; diagnostics suppressed"
        print(json.dumps(report, sort_keys=True))
        return 2

    if args.reconcile:
        reconciled = run(compose + ["up", "-d", "--no-deps", "--no-build", "--pull", "never", *SERVICES], timeout=180)
        report["checks"]["project_reconcile"] = "PASS" if reconciled.returncode == 0 else "FAIL"
        if reconciled.returncode:
            report["overall"] = "FAIL"
            report["reason"] = "Isolated project reconciliation failed; output suppressed"
            print(json.dumps(report, sort_keys=True))
            return 2

    credentials = HARNESS / "secrets"
    try:
        prom_password = (credentials / "prometheus-operator-password").read_text().strip()
        grafana_password = (credentials / "grafana-admin-password").read_text().strip()
        if not prom_password or not grafana_password:
            raise ValueError("empty")
    except (OSError, UnicodeError, ValueError):
        report["overall"] = "BLOCKED"
        report["reason"] = "Synthetic credential files unavailable or invalid"
        print(json.dumps(report, sort_keys=True))
        return 2

    status, _ = http_json(PROM_URL + "/api/v1/targets")
    report["checks"]["prometheus_rejects_anonymous"] = "PASS" if status == 401 else ("BLOCKED" if status == -1 else "FAIL")
    status, targets = http_json(PROM_URL + "/api/v1/targets", "operator", prom_password)
    report["checks"]["prometheus_basic_auth"] = "PASS" if status == 200 else ("BLOCKED" if status == -1 else "FAIL")
    report["checks"]["prometheus_api_reachable"] = "PASS" if status == 200 else ("BLOCKED" if status == -1 else "FAIL")
    if status == 200:
        active = targets.get("data", {}).get("activeTargets", [])
        selected = [t for t in active if t.get("labels", {}).get("job") in {"host", "node-exporter", "cadvisor"}]
        report["targets"] = [{"job": t.get("labels", {}).get("job"), "health": t.get("health")} for t in selected]
        report["checks"]["scrape_targets"] = "PASS" if len(selected) >= 2 and all(t.get("health") == "up" for t in selected) else "FAIL"
    else:
        report["checks"]["scrape_targets"] = "BLOCKED"

    expected_queries = {
        "host_cpu": 'node_cpu_seconds_total{mode="idle"}',
        "host_memory": "node_memory_MemAvailable_bytes",
        "host_disk": 'node_filesystem_size_bytes{mountpoint="/"}',
        "host_network_rx": "node_network_receive_bytes_total",
        "host_network_tx": "node_network_transmit_bytes_total",
        "host_network_interfaces": "node_network_receive_bytes_total",
        "host_disk_read": "node_disk_read_bytes_total",
        "host_disk_write": "node_disk_written_bytes_total",
        "container_cpu": 'container_cpu_usage_seconds_total{id!="",name!=""}',
        "container_memory": 'container_memory_working_set_bytes{id!="",name!=""}',
        "container_network_rx": 'container_network_receive_bytes_total{id!="",name!=""}',
        "container_network_tx": 'container_network_transmit_bytes_total{id!="",name!=""}',
        "container_disk_read": 'container_fs_reads_bytes_total{id!="",name!=""}',
        "container_disk_write": 'container_fs_writes_bytes_total{id!="",name!=""}',
        "container_processes": 'container_processes{id!="",name!=""}',
    }
    query_results = {}
    for name, query in expected_queries.items():
        code, series = prometheus_query(query, prom_password)
        query_results[name] = series
        report.setdefault("metric_families", {})[name] = {"http": code, "series": len(series)}
    interfaces = sorted({series.get("metric", {}).get("device", "") for series in query_results["host_network_interfaces"]})
    report["host_interfaces"] = interfaces
    metrics_blocked = any(item["http"] == -1 for item in report["metric_families"].values())
    report["checks"]["host_interfaces"] = "PASS" if {"ens33", "ens37"}.issubset(interfaces) else ("BLOCKED" if metrics_blocked else "FAIL")
    host_metrics_ok = all(query_results[name] for name in (
        "host_cpu", "host_memory", "host_disk", "host_network_rx", "host_network_tx",
        "host_disk_read", "host_disk_write"))
    report["checks"]["host_metrics"] = "PASS" if host_metrics_ok else ("BLOCKED" if metrics_blocked else "FAIL")
    container_names = ["container_cpu", "container_memory", "container_network_rx", "container_network_tx"]
    labels_ok = all(any("id" in x.get("metric", {}) and "name" in x.get("metric", {}) for x in query_results[n]) for n in container_names)
    container_metrics_ok = all(query_results[n] for n in container_names)
    report["checks"]["cadvisor_container_metrics"] = "PASS" if container_metrics_ok and labels_ok else ("BLOCKED" if metrics_blocked else "FAIL")
    report["checks"]["container_identification"] = "PASS" if labels_ok else ("BLOCKED" if metrics_blocked else "FAIL")
    report["checks"]["cadvisor_optional_metrics"] = "PASS" if all(query_results[n] for n in (
        "container_disk_read", "container_disk_write", "container_processes")) else ("BLOCKED" if metrics_blocked else "FAIL")

    status, health = http_json(GRAFANA_URL + "/api/health", "admin", grafana_password)
    report["checks"]["grafana_health_api"] = "PASS" if status == 200 and health.get("database") == "ok" else ("BLOCKED" if status == -1 else "FAIL")
    status, datasource = http_json(GRAFANA_URL + "/api/datasources/uid/prometheus/health", "admin", grafana_password)
    report["checks"]["grafana_prometheus_datasource"] = "PASS" if status == 200 and datasource.get("status") == "OK" else ("BLOCKED" if status == -1 else "FAIL")
    status, preferences = http_json(GRAFANA_URL + "/api/org/preferences", "admin", grafana_password)
    home_status, home = http_json(GRAFANA_URL + "/api/dashboards/home", "admin", grafana_password)
    home_uid = home.get("dashboard", {}).get("uid")
    report["checks"]["default_home_dashboard"] = "PASS" if home_status == 200 and home_uid == "streaming-platform-overview" else ("BLOCKED" if home_status == -1 else "FAIL")
    report["grafana_home"] = {"http": home_status, "uid": home_uid,
                               "homeDashboardId": preferences.get("homeDashboardId") if status == 200 else None}
    dashboard_status = {}
    for uid in DASHBOARDS:
        code, dashboard = http_json(GRAFANA_URL + "/api/dashboards/uid/" + uid, "admin", grafana_password)
        if code == 200:
            dash = dashboard.get("dashboard", {})
            dashboard_status[uid] = {"http": code, "available": dash.get("uid") == uid,
                                     "refresh": dash.get("refresh"), "time": dash.get("time")}
        else:
            dashboard_status[uid] = {"http": code, "available": False}
    report["dashboards"] = dashboard_status
    report["checks"]["provisioned_dashboards"] = "PASS" if all(v["available"] for v in dashboard_status.values()) else (
        "BLOCKED" if any(v.get("http") == -1 for v in dashboard_status.values()) else "FAIL")
    report["checks"]["dashboard_defaults"] = "PASS" if all(
        value.get("refresh") == "30s" and value.get("time") == {"from": "now-15m", "to": "now"}
        for value in dashboard_status.values()) else ("BLOCKED" if any(
            value.get("http") == -1 for value in dashboard_status.values()) else "FAIL")

    health_check, service_status = inspect_health(compose)
    report["checks"]["service_availability"] = health_check["status"]
    report["services"] = service_status
    report["checks"]["loopback_only_or_unpublished"] = (
        "BLOCKED" if not service_status else ("PASS" if all(
            all(ip in {"127.0.0.1", "::1"} for ip in item["published_host_ips"])
            for item in service_status.values()) else "FAIL"))
    if health_check["status"] == "PASS":
        grafana_id = run(compose + ["ps", "-q", "grafana"]).stdout.strip()
        uid = run(["docker", "exec", grafana_id, "id", "-u"]) if grafana_id else None
        report["checks"]["grafana_runtime_uid_472"] = "PASS" if uid and uid.returncode == 0 and uid.stdout.strip() == "472" else "FAIL"
    if health_check["status"] != "PASS":
        report["checks"]["service_availability_details"] = health_check

    # Capture Prometheus series/rate and the project Prometheus volume before
    # and after the observation window. Docker output is parsed and never echoed.
    def storage_snapshot():
        status_code, tsdb = http_json(PROM_URL + "/api/v1/status/tsdb", "operator", prom_password)
        rate_code, rate_series = prometheus_query("rate(prometheus_tsdb_head_samples_appended_total[5m])", prom_password)
        service_ids = run(compose + ["ps", "-q", "prometheus"])
        ids = [value for value in service_ids.stdout.splitlines() if value]
        if status_code != 200 or rate_code != 200 or not rate_series or service_ids.returncode or len(ids) != 1:
            return None
        du = run(["docker", "exec", ids[0], "du", "-sb", "/prometheus"])
        if du.returncode or not du.stdout.split():
            return None
        head = tsdb.get("data", {}).get("headStats", {})
        if head.get("numSeries") is None:
            return None
        return {"active_series": head.get("numSeries"),
                "samples_per_second": [float(x["value"][1]) for x in rate_series if x.get("value")],
                "storage_bytes": int(du.stdout.split()[0])}

    start_storage = storage_snapshot()
    # Persist only sanitized status/results. Resource samples contain Docker's
    # non-secret counters and bounded service labels; credentials are never written.
    output = HARNESS / "fix06-acceptance-evidence.json"
    samples = []
    start = time.monotonic()
    deadline = start + args.duration_seconds
    try:
        while True:
            services = collect_resource_sample(compose)
            samples.append({"elapsed_seconds": round(time.monotonic() - start, 1), "services": services})
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(args.interval_seconds, remaining))
        report["resource_samples"] = len(samples)
        report["resource_duration_seconds"] = round(samples[-1]["elapsed_seconds"], 1)
        report["resource_summary"] = summarize_resources(samples)
        report["checks"]["resource_window_600s"] = "PASS" if report["resource_duration_seconds"] >= 600 else "FAIL"
    except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError, json.JSONDecodeError):
        report["checks"]["resource_window_600s"] = "BLOCKED"
        report["resource_samples"] = len(samples)
    end_storage = storage_snapshot()
    report["prometheus_storage"] = {"start": start_storage, "end": end_storage}
    if start_storage and end_storage:
        report["prometheus_storage"]["storage_growth_bytes"] = end_storage["storage_bytes"] - start_storage["storage_bytes"]
        report["prometheus_storage"]["active_series_delta"] = end_storage["active_series"] - start_storage["active_series"]
    report["checks"]["tsdb_storage_and_ingest"] = "PASS" if start_storage and end_storage else "BLOCKED"

    statuses = list(report["checks"].values())
    report["overall"] = "PASS" if statuses and all(value == "PASS" for value in statuses) else (
        "BLOCKED" if "BLOCKED" in statuses else ("FAIL" if "FAIL" in statuses else "NOT RUN"))
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    output.chmod(0o600)
    printable = {key: value for key, value in report.items() if key != "resource_summary"}
    printable["evidence_file"] = str(output)
    print(json.dumps(printable, sort_keys=True))
    return 0 if report["overall"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
