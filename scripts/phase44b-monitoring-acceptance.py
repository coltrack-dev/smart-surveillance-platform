#!/usr/bin/env python3
"""Reconcile and verify only the isolated Phase 4.4B monitoring project."""

import argparse
import base64
import ipaddress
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
    "compose_config", "project_reconcile", "readiness", "prometheus_rejects_anonymous", "prometheus_basic_auth",
    "scrape_targets", "prometheus_api_reachable", "host_interfaces", "host_metrics",
    "cadvisor_raw_metrics", "cadvisor_container_metrics", "container_identification",
    "container_name_labels", "cadvisor_optional_metrics", "grafana_health_api",
    "grafana_prometheus_datasource", "default_home_dashboard", "provisioned_dashboards",
    "dashboard_defaults", "service_availability", "loopback_only_or_unpublished",
    "grafana_runtime_uid_472", "node_exporter_private_host_bind", "host_network_source_comparison",
    "service_availability_after_diagnostics", "resource_window_600s",
    "tsdb_storage_and_ingest",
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
        kind = "authentication" if error.code in (401, 403) else "http"
        return error.code, {"_error_kind": kind}
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        reason = getattr(error, "reason", error)
        return -1, {"_error_kind": "connection", "_error_detail": type(reason).__name__ + ": " + str(reason)}


def response_category(status, body=None):
    if status == -1:
        return "connection_error"
    if status in (401, 403):
        return "authentication_error"
    if status >= 400:
        return "http_error"
    if status == 200 and body is not None and body.get("data", {}).get("result") == []:
        return "empty_series"
    return "success"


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
        command = record.get("Config", {}).get("Cmd") or []
        listen_address = next((arg.split("=", 1)[1] for arg in command
                              if arg.startswith("--web.listen-address=")), None)
        by_service[service] = {"state": state.get("Status"), "health": health, "configured_user": user,
                               "published_host_ips": sorted({item.get("HostIp", "") for item in published}),
                               "network_mode": record.get("HostConfig", {}).get("NetworkMode"),
                               "web_listen_address": listen_address}
    if set(by_service) != set(SERVICES):
        return {"status": "FAIL", "reason": "Container labels did not match the isolated project"}, by_service
    unhealthy = [s for s, v in by_service.items()
                 if v["state"] != "running" or (s != "node-exporter" and v["health"] != "healthy")]
    return {"status": "PASS" if not unhealthy else "FAIL", "unhealthy": unhealthy}, by_service


def wait_for_readiness(compose, timeout_seconds, poll_seconds):
    deadline = time.monotonic() + timeout_seconds
    last_result, last_services = {"status": "NOT RUN"}, {}
    while True:
        last_result, last_services = inspect_health(compose)
        if last_result["status"] == "PASS":
            return last_result, last_services, round(timeout_seconds - max(0, deadline - time.monotonic()), 1)
        if last_result["status"] == "BLOCKED" or time.monotonic() >= deadline:
            return last_result, last_services, round(timeout_seconds - max(0, deadline - time.monotonic()), 1)
        time.sleep(min(poll_seconds, max(0, deadline - time.monotonic())))


def project_container_ids(compose):
    result = run(compose + ["ps", "-q", *SERVICES])
    ids = [value for value in result.stdout.splitlines() if value]
    if result.returncode or len(ids) != len(SERVICES):
        return None
    inspected = run(["docker", "inspect", *ids])
    if inspected.returncode:
        return None
    found = {}
    for record in json.loads(inspected.stdout):
        labels = record.get("Config", {}).get("Labels") or {}
        if labels.get("com.docker.compose.project") != PROJECT:
            continue
        service = labels.get("com.docker.compose.service")
        if service in SERVICES:
            found[service] = record.get("Id", "").lower()
    return found if set(found) == set(SERVICES) else None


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


def storage_snapshot(compose, password):
    status_code, tsdb = http_json(PROM_URL + "/api/v1/status/tsdb", "operator", password)
    if status_code != 200:
        return None, {"check": "tsdb_status_api", "http": status_code,
                      "category": response_category(status_code, tsdb),
                      "transport_detail": tsdb.get("_error_detail")}
    rate_code, rate_series = prometheus_query("rate(prometheus_tsdb_head_samples_appended_total[5m])", password)
    if rate_code != 200 or not rate_series:
        return None, {"check": "samples_per_second", "http": rate_code,
                      "category": "empty_series" if rate_code == 200 else response_category(rate_code),
                      "reason": "Prometheus self-scrape must expose the TSDB append counter"}
    service_ids = run(compose + ["ps", "-q", "prometheus"])
    ids = [value for value in service_ids.stdout.splitlines() if value]
    if service_ids.returncode or len(ids) != 1:
        return None, {"check": "prometheus_container_lookup", "category": "blocked"}
    du = run(["docker", "exec", ids[0], "du", "-sb", "/prometheus"])
    if du.returncode or not du.stdout.split():
        return None, {"check": "prometheus_storage_size", "category": "blocked",
                      "reason": "project Prometheus container could not measure /prometheus"}
    head = tsdb.get("data", {}).get("headStats", {})
    if head.get("numSeries") is None:
        return None, {"check": "active_series", "category": "invalid_response"}
    return {"active_series": head.get("numSeries"),
            "samples_per_second": [float(x["value"][1]) for x in rate_series if x.get("value")],
            "storage_bytes": int(du.stdout.split()[0])}, {"check": "complete", "category": "success"}


def loopback_or_unpublished(services):
    return bool(services) and all(
        all(ip in {"127.0.0.1", "::1"} for ip in item.get("published_host_ips", []))
        for item in services.values())


def private_gateway_bind(services, gateway):
    try:
        address = ipaddress.ip_address(gateway)
    except ValueError:
        return False
    node = services.get("node-exporter", {})
    return (address.is_private and node.get("network_mode") == "host"
            and node.get("web_listen_address") == f"{gateway}:9100")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("readiness", "diagnostics"), default="diagnostics")
    parser.add_argument("--reconcile", action="store_true", help="reconcile only the four existing project services")
    parser.add_argument("--wait-seconds", type=int, default=300)
    parser.add_argument("--poll-seconds", type=int, default=5)
    parser.add_argument("--measure-resources", action="store_true", help="collect a >=600s resource/TSDB window after diagnostics")
    parser.add_argument("--duration-seconds", type=int, default=600)
    parser.add_argument("--interval-seconds", type=int, default=15)
    args = parser.parse_args()
    if args.wait_seconds <= 0 or args.poll_seconds <= 0 or args.interval_seconds <= 0:
        parser.error("wait, poll and sampling intervals must be positive")
    if args.measure_resources and args.duration_seconds < 600:
        parser.error("resource measurement duration must be at least 600 seconds")

    os.umask(0o077)
    compose = compose_args()
    report = {"project": PROJECT, "mode": args.mode,
              "checks": {name: "NOT RUN" for name in CHECK_NAMES}, "services": {}, "resource_samples": 0}
    output = HARNESS / "fix06-acceptance-evidence.json"

    def finish(active_checks):
        statuses = [report["checks"].get(name, "NOT RUN") for name in active_checks]
        report["overall"] = "PASS" if statuses and all(x == "PASS" for x in statuses) else (
            "BLOCKED" if "BLOCKED" in statuses else ("FAIL" if "FAIL" in statuses else "NOT RUN"))
        output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        output.chmod(0o600)
        printable = {key: value for key, value in report.items() if key != "resource_summary"}
        printable["evidence_file"] = str(output)
        print(json.dumps(printable, sort_keys=True))
        return 0 if report["overall"] == "PASS" else 1

    if not all(path.is_file() for path in (HARNESS / "monitoring.env", HARNESS / "compose.smoke.yml")):
        report["reason"] = "Isolated harness inputs are unavailable"
        return finish(("compose_config",))

    config = run(compose + ["config", "--quiet"])
    report["checks"]["compose_config"] = "PASS" if config.returncode == 0 else "FAIL"
    if config.returncode:
        report["reason"] = "Quiet Compose validation failed; command output suppressed"
        return finish(("compose_config",))

    if args.reconcile:
        reconciled = run(compose + ["up", "-d", "--no-deps", "--no-build", "--pull", "missing", *SERVICES], timeout=600)
        report["checks"]["project_reconcile"] = "PASS" if reconciled.returncode == 0 else "FAIL"
        if reconciled.returncode:
            report["reason"] = "Isolated project reconciliation failed; command output suppressed"
            return finish(("compose_config", "project_reconcile"))

    readiness, service_status, waited = wait_for_readiness(compose, args.wait_seconds, args.poll_seconds)
    report["checks"]["readiness"] = readiness["status"]
    report["services"] = service_status
    report["checks"]["service_availability"] = readiness["status"]
    report["checks"]["loopback_only_or_unpublished"] = "PASS" if loopback_or_unpublished(service_status) else (
        "BLOCKED" if readiness["status"] == "BLOCKED" else "FAIL")
    report["readiness_waited_seconds"] = waited
    if args.mode == "readiness":
        report["checks"]["service_availability"] = readiness["status"]
        if readiness["status"] != "PASS":
            report["reason"] = "Project-scoped services did not reach readiness"
        active = ["compose_config", "readiness", "service_availability"]
        if args.reconcile:
            active.append("project_reconcile")
        return finish(active)
    if readiness["status"] != "PASS":
        report["checks"]["service_availability"] = readiness["status"]
        report["reason"] = "Diagnostics skipped until project services are ready"
        active = ["compose_config", "readiness", "service_availability"]
        if args.reconcile:
            active.append("project_reconcile")
        return finish(active)

    credentials = HARNESS / "secrets"
    try:
        prom_password = (credentials / "prometheus-operator-password").read_text().strip()
        grafana_password = (credentials / "grafana-admin-password").read_text().strip()
        if not prom_password or not grafana_password:
            raise ValueError("empty")
    except (OSError, UnicodeError, ValueError):
        report["reason"] = "Synthetic credential files unavailable or invalid"
        report["checks"]["prometheus_api_reachable"] = "BLOCKED"
        return finish(("compose_config", "readiness", "prometheus_api_reachable"))

    anon_status, _ = http_json(PROM_URL + "/api/v1/targets")
    report["checks"]["prometheus_rejects_anonymous"] = "PASS" if anon_status == 401 else (
        "BLOCKED" if anon_status == -1 else "FAIL")
    status, targets = http_json(PROM_URL + "/api/v1/targets", "operator", prom_password)
    report["checks"]["prometheus_basic_auth"] = "PASS" if status == 200 else (
        "BLOCKED" if status == -1 else "FAIL")
    report["checks"]["prometheus_api_reachable"] = "PASS" if status == 200 else (
        "BLOCKED" if status == -1 else "FAIL")
    report["prometheus_api"] = {"http": status, "category": response_category(status, targets),
                                "transport_detail": targets.get("_error_detail")}
    if status == 200:
        active_targets = targets.get("data", {}).get("activeTargets", [])
        selected = [t for t in active_targets if t.get("labels", {}).get("job") in {
            "host", "node-exporter", "cadvisor", "prometheus"}]
        report["targets"] = [{"job": t.get("labels", {}).get("job"), "health": t.get("health")} for t in selected]
        has_host = any(t.get("labels", {}).get("job") == "host" and t.get("health") == "up" for t in selected)
        has_cadvisor = any(t.get("labels", {}).get("job") == "cadvisor" and t.get("health") == "up" for t in selected)
        report["checks"]["scrape_targets"] = "PASS" if has_host and has_cadvisor else "FAIL"
    else:
        report["checks"]["scrape_targets"] = "BLOCKED" if status == -1 else "FAIL"

    expected_queries = {
        "host_cpu": 'node_cpu_seconds_total{mode="idle"}',
        "host_memory": "node_memory_MemAvailable_bytes",
        "host_disk": 'node_filesystem_size_bytes{mountpoint="/"}',
        "host_network_rx": "node_network_receive_bytes_total",
        "host_network_tx": "node_network_transmit_bytes_total",
        "host_disk_read": "node_disk_read_bytes_total",
        "host_disk_write": "node_disk_written_bytes_total",
    }
    query_results, family_status = {}, {}
    for name, query in expected_queries.items():
        code, series = prometheus_query(query, prom_password)
        query_results[name] = series
        family_status[name] = {"http": code, "category": response_category(code, {"data": {"result": series}}),
                               "series": len(series)}
    interfaces = sorted({s.get("metric", {}).get("device", "") for s in query_results["host_network_rx"]})
    report["host_interfaces"] = interfaces
    report["checks"]["host_interfaces"] = "PASS" if {"ens33", "ens37"}.issubset(interfaces) else (
        "BLOCKED" if any(v["http"] == -1 for v in family_status.values()) else "FAIL")
    report["checks"]["host_metrics"] = "PASS" if all(query_results[name] for name in expected_queries) else (
        "BLOCKED" if any(v["http"] == -1 for v in family_status.values()) else "FAIL")

    node_id = run(compose + ["ps", "-q", "node-exporter"]).stdout.strip()
    source_netdev = run(["docker", "exec", node_id, "cat", "/proc/net/dev"]) if node_id else None
    host_netdev = {}
    if source_netdev and source_netdev.returncode == 0:
        for line in source_netdev.stdout.splitlines()[2:]:
            if ":" not in line:
                continue
            device, counters = line.split(":", 1)
            values = counters.split()
            if len(values) >= 9:
                host_netdev[device.strip()] = {"rx_bytes": int(values[0]), "tx_bytes": int(values[8])}
    prom_net = {}
    for direction, family in (("rx_bytes", "host_network_rx"), ("tx_bytes", "host_network_tx")):
        for series in query_results[family]:
            device = series.get("metric", {}).get("device")
            if not device:
                continue
            prom_net.setdefault(device, {})[direction] = float(series.get("value", [0, 0])[1])
    report["host_network_comparison"] = {
        device: {"host_proc": values, "prometheus": prom_net.get(device, {})}
        for device, values in host_netdev.items() if device in {"ens33", "ens37"}}
    report["checks"]["host_network_source_comparison"] = "PASS" if (
        {"ens33", "ens37"}.issubset(host_netdev) and
        all(set(prom_net.get(device, {})) == {"rx_bytes", "tx_bytes"} for device in ("ens33", "ens37"))) else (
        "BLOCKED" if not source_netdev or source_netdev.returncode else "FAIL")

    container_families = {
        "container_cpu": "container_cpu_usage_seconds_total",
        "container_memory": "container_memory_working_set_bytes",
        "container_network_rx": "container_network_receive_bytes_total",
        "container_network_tx": "container_network_transmit_bytes_total",
        "container_disk_read": "container_fs_reads_bytes_total",
        "container_disk_write": "container_fs_writes_bytes_total",
        "container_processes": "container_processes",
    }
    metric_results = {}
    for name, metric in container_families.items():
        code, raw = prometheus_query(metric, prom_password)
        id_code, identified = prometheus_query(metric + '{id!=""}', prom_password)
        container_code, containers = prometheus_query(metric + '{id!="",id!="/"}', prom_password)
        name_code, named = prometheus_query(metric + '{name!=""}', prom_password)
        non_root = [s for s in containers if s.get("metric", {}).get("id") not in (None, "", "/")]
        ids = sorted({s.get("metric", {}).get("id", "") for s in non_root})
        metric_results[name] = {"raw": raw, "identified": non_root}
        report.setdefault("metric_families", {})[name] = {
            "raw_http": code, "raw_category": response_category(code, {"data": {"result": raw}}),
            "raw_series": len(raw), "id_label_http": id_code, "id_label_series": len(identified),
            "non_root_container_http": container_code, "non_root_container_series": len(non_root),
            "container_ids": len(ids), "name_label_http": name_code, "name_label_series": len(named),
            "docker_names_available": bool(named),
        }
    core_metrics = ("container_cpu", "container_memory", "container_network_rx", "container_network_tx")
    raw_available = all(report["metric_families"][n]["raw_series"] > 0 for n in core_metrics)
    report["checks"]["cadvisor_raw_metrics"] = "PASS" if raw_available else (
        "BLOCKED" if any(report["metric_families"][n]["raw_http"] == -1 for n in core_metrics) else "FAIL")
    per_container_available = all(report["metric_families"][n]["non_root_container_series"] > 0 for n in core_metrics)
    report["checks"]["cadvisor_container_metrics"] = "PASS" if per_container_available else (
        "BLOCKED" if any(report["metric_families"][n]["raw_http"] == -1 for n in core_metrics) else "FAIL")
    project_ids = project_container_ids(compose)
    service_identity = {}
    if project_ids:
        ids_by_core_metric = {name: [s.get("metric", {}).get("id", "") for s in metric_results[name]["identified"]]
                              for name in core_metrics}
        for service, container_id in project_ids.items():
            service_identity[service] = all(any(container_id in value for value in ids_by_core_metric[name])
                                            for name in core_metrics)
    report["container_identity"] = service_identity
    report["checks"]["container_identification"] = "PASS" if service_identity and all(service_identity.values()) else (
        "BLOCKED" if project_ids is None else "FAIL")
    name_series_total = sum(report["metric_families"][n]["name_label_series"] for n in core_metrics)
    report["checks"]["container_name_labels"] = "PASS" if name_series_total else "BLOCKED"
    optional = ("container_disk_read", "container_disk_write", "container_processes")
    report["checks"]["cadvisor_optional_metrics"] = "PASS" if all(
        report["metric_families"][n]["non_root_container_series"] > 0 for n in optional) else (
            "BLOCKED" if any(report["metric_families"][n]["raw_http"] == -1 for n in optional) else "FAIL")

    status, health = http_json(GRAFANA_URL + "/api/health", "admin", grafana_password)
    report["checks"]["grafana_health_api"] = "PASS" if status == 200 and health.get("database") == "ok" else (
        "BLOCKED" if status == -1 else "FAIL")
    report["grafana_health_api_result"] = {"http": status, "category": response_category(status, health),
                                           "transport_detail": health.get("_error_detail")}
    status, datasource = http_json(GRAFANA_URL + "/api/datasources/uid/prometheus/health", "admin", grafana_password)
    report["checks"]["grafana_prometheus_datasource"] = "PASS" if status == 200 and datasource.get("status") == "OK" else (
        "BLOCKED" if status == -1 else "FAIL")
    report["grafana_datasource"] = {"http": status, "status": datasource.get("status"),
                                    "category": response_category(status, datasource),
                                    "transport_detail": datasource.get("_error_detail")}
    pref_status, preferences = http_json(GRAFANA_URL + "/api/org/preferences", "admin", grafana_password)
    home_status, home = http_json(GRAFANA_URL + "/api/dashboards/home", "admin", grafana_password)
    home_uid = home.get("dashboard", {}).get("uid")
    report["checks"]["default_home_dashboard"] = "PASS" if home_status == 200 and home_uid == "streaming-platform-overview" else (
        "BLOCKED" if home_status == -1 else "FAIL")
    report["grafana_home"] = {"http": home_status, "uid": home_uid,
                               "homeDashboardId": preferences.get("homeDashboardId") if pref_status == 200 else None,
                               "category": response_category(home_status, home),
                               "transport_detail": home.get("_error_detail")}
    dashboard_status = {}
    for uid in DASHBOARDS:
        code, dashboard = http_json(GRAFANA_URL + "/api/dashboards/uid/" + uid, "admin", grafana_password)
        dash = dashboard.get("dashboard", {})
        dashboard_status[uid] = {"http": code, "category": response_category(code, dashboard),
                                 "available": code == 200 and dash.get("uid") == uid,
                                 "refresh": dash.get("refresh"), "time": dash.get("time"),
                                 "transport_detail": dashboard.get("_error_detail")}
    report["dashboards"] = dashboard_status
    report["checks"]["provisioned_dashboards"] = "PASS" if all(v["available"] for v in dashboard_status.values()) else (
        "BLOCKED" if any(v["http"] == -1 for v in dashboard_status.values()) else "FAIL")
    report["checks"]["dashboard_defaults"] = "PASS" if all(
        v.get("refresh") == "30s" and v.get("time") == {"from": "now-15m", "to": "now"}
        for v in dashboard_status.values()) else ("BLOCKED" if any(v["http"] == -1 for v in dashboard_status.values()) else "FAIL")

    gateway = None
    try:
        for line in (HARNESS / "monitoring.env").read_text().splitlines():
            if line.startswith("STREAMING_PRODUCTION_APP_GATEWAY_IP="):
                gateway = line.partition("=")[2]
                break
    except OSError:
        pass
    node_status = service_status.get("node-exporter", {})
    report["checks"]["node_exporter_private_host_bind"] = "PASS" if private_gateway_bind(service_status, gateway) else (
        "BLOCKED" if readiness["status"] == "BLOCKED" else "FAIL")

    if args.measure_resources:
        start_storage, start_storage_reason = storage_snapshot(compose, prom_password)
        samples = []
        start = time.monotonic()
        deadline = start + args.duration_seconds
        try:
            while True:
                rows = collect_resource_sample(compose)
                samples.append({"elapsed_seconds": round(time.monotonic() - start, 1), "services": rows})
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
        end_storage, end_storage_reason = storage_snapshot(compose, prom_password)
        report["prometheus_storage"] = {"start": start_storage, "end": end_storage,
                                         "start_diagnostic": start_storage_reason,
                                         "end_diagnostic": end_storage_reason}
        if start_storage and end_storage:
            report["prometheus_storage"]["storage_growth_bytes"] = end_storage["storage_bytes"] - start_storage["storage_bytes"]
            report["prometheus_storage"]["active_series_delta"] = end_storage["active_series"] - start_storage["active_series"]
            report["prometheus_storage"]["sample_rate_average"] = end_storage["samples_per_second"]
        report["checks"]["tsdb_storage_and_ingest"] = "PASS" if start_storage and end_storage else "BLOCKED"

    final_health, final_services = inspect_health(compose)
    report["checks"]["service_availability_after_diagnostics"] = final_health["status"]
    report["services_after_diagnostics"] = final_services
    active = ["compose_config", "readiness", "prometheus_rejects_anonymous", "prometheus_basic_auth",
              "scrape_targets", "prometheus_api_reachable", "host_interfaces", "host_metrics",
              "host_network_source_comparison", "node_exporter_private_host_bind", "cadvisor_raw_metrics",
              "cadvisor_container_metrics", "container_identification", "grafana_health_api",
              "grafana_prometheus_datasource", "default_home_dashboard", "provisioned_dashboards",
              "dashboard_defaults", "service_availability", "loopback_only_or_unpublished",
              "service_availability_after_diagnostics"]
    if args.reconcile:
        active.append("project_reconcile")
    if final_health["status"] == "PASS":
        grafana_id = run(compose + ["ps", "-q", "grafana"]).stdout.strip()
        uid = run(["docker", "exec", grafana_id, "id", "-u"]) if grafana_id else None
        report["checks"]["grafana_runtime_uid_472"] = "PASS" if uid and uid.returncode == 0 and uid.stdout.strip() == "472" else "FAIL"
        active.append("grafana_runtime_uid_472")
    if args.measure_resources:
        active.extend(("resource_window_600s", "tsdb_storage_and_ingest"))
    return finish(active)


if __name__ == "__main__":
    raise SystemExit(main())
