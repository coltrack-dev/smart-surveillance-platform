#!/usr/bin/env python3
"""Manage and accept the independent operational-host monitoring project."""

import argparse
import base64
import ipaddress
import hashlib
import json
import os
import re
import socket
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


ROOT = Path(os.environ.get("STREAMING_MONITORING_ROOT", "/opt/streaming-monitoring"))
PROJECT = os.environ.get("STREAMING_MONITORING_PROJECT", "streaming-monitoring")
APP_PROJECT = os.environ.get("STREAMING_MONITORING_APPLICATION_PROJECT", "phase426b-imac18-2")
APPLICATION_SERVICES = frozenset({
    "broadcast-player", "camera-gateway", "camera-service", "identity-service", "kafka", "keycloak",
    "keycloak-postgres", "mediamtx", "playback-rate-limiter", "stream-service", "streaming-postgres",
    "video-ingest-agent", "websocket-service",
})
APP_SERVICES = len(APPLICATION_SERVICES)
BASELINE = ROOT / "state/application-baseline.json"
EVIDENCE = ROOT / "state/acceptance-evidence.json"
PROM_URL = os.environ.get("STREAMING_MONITORING_PROMETHEUS_URL", "http://127.0.0.1:9090")
GRAFANA_URL = os.environ.get("STREAMING_MONITORING_GRAFANA_URL", "http://127.0.0.1:3000")
MONITOR_SERVICES = ("prometheus", "grafana", "node-exporter", "docker-api-proxy", "docker-api-filter",
                    "docker-container-exporter", "cadvisor")
IMAGES = (
    "prom/prometheus@sha256:1f0f50f06acaceb0f5670d2c8a658a599affe7b0d8e78b898c1035653849a702",
    "grafana/grafana:11.5.2@sha256:8b37a2f028f164ce7b9889e1765b9d6ee23fec80f871d156fbf436d6198d32b7",
    "quay.io/prometheus/node-exporter@sha256:337ff1d356b68d39cef853e8c6345de11ce7556bb34cda8bd205bcf2ed30b565",
    "ghcr.io/google/cadvisor:v0.61.1@sha256:9def5b7a01cbf75bad93197bacc08f8e9139223c02083c940dbbd4811a48fb1b",
    "ghcr.io/tecnativa/docker-socket-proxy:3.4@sha256:2e3ffc7ffa5d05ea6754f1905b96fec5d06df3039463fd31eb2ad7abb8c800f5",
    "python:3.13.11-alpine3.23@sha256:0d8324e4e3453ec8586b886b95e8fc901689f936c413fdf6ae7d93a32a95956e",
)


def run(args, timeout=60, check=False, env=None, input_text=None):
    child_env = os.environ.copy()
    if env:
        child_env.update(env)
    result = subprocess.run(args, text=True, input=input_text, capture_output=True, timeout=timeout, check=False, env=child_env)
    if check and result.returncode:
        diagnostic = (result.stderr or result.stdout).strip()
        diagnostic = re.sub(r"(?i)(password|token|secret)([=: ])+[^\s,;]+", r"\1=[redacted]", diagnostic)
        raise RuntimeError(f"{args[0]} operation failed (exit {result.returncode}): {diagnostic[:500]}")
    return result


def compose(*args, timeout=120, check=False, env=None):
    return run(["docker", "compose", "--project-name", PROJECT,
                "--env-file", str(ROOT / "monitoring.env"),
                "--file", os.environ.get("STREAMING_MONITORING_COMPOSE_FILE", str(ROOT / "docker-compose.imac-monitoring.yml")),
                *args], timeout=timeout, check=check, env=env)


APPLICATION_TARGETS = {
    "stream-service": "stream-service",
    "camera-gateway": "camera-gateway",
    "video-ingest-agent": "video-ingest-agent",
    "mediamtx": "mediamtx",
    "keycloak": "keycloak",
}


def monitoring_settings():
    settings = {}
    env_file = ROOT / "monitoring.env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                settings[key.strip()] = value.strip()
    return settings


def application_scraping_enabled():
    return monitoring_settings().get("MONITORING_APPLICATION_SCRAPING_ENABLED", "false").lower() == "true"


def application_project():
    return monitoring_settings().get("MONITORING_APPLICATION_PROJECT", APP_PROJECT)


def application_network_name():
    return monitoring_settings().get("MONITORING_APPLICATION_NETWORK", "streaming-monitoring-application-observe")


def configured_application_targets():
    configured = monitoring_settings().get("MONITORING_APPLICATION_TARGETS", "")
    if not configured:
        return APPLICATION_TARGETS
    try:
        targets = json.loads(configured)
    except json.JSONDecodeError as error:
        raise RuntimeError("Configured application target map is invalid JSON") from error
    if (not isinstance(targets, dict) or not targets or any(
            not isinstance(key, str) or not key or not isinstance(alias, str) or not alias
            for key, alias in targets.items())):
        raise RuntimeError("Configured application target map must map service names to network aliases")
    return targets


def configured_application_inventory():
    configured = monitoring_settings().get("MONITORING_APPLICATION_EXPECTED_CONTAINERS", "")
    if not configured:
        return None
    try:
        inventory = json.loads(configured)
    except json.JSONDecodeError as error:
        raise RuntimeError("Configured application inventory is invalid JSON") from error
    if (not isinstance(inventory, list) or not inventory or any(
            not isinstance(item, str) or not item for item in inventory) or len(set(inventory)) != len(inventory)):
        raise RuntimeError("Configured application inventory must be a unique non-empty service-name list")
    return set(inventory)


def application_target_containers():
    project = application_project()
    inventory = configured_application_inventory()
    if inventory is not None and (project.startswith(("phase426b-", "phase43-", "phase37f-", "phase34-"))):
        raise RuntimeError("Application scrape target project identifies an operational deployment")
    target_map = configured_application_targets()
    if inventory is not None:
        listed = run(["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={project}"])
        if listed.returncode:
            raise RuntimeError("Unable to enumerate the configured application project inventory")
        ids = listed.stdout.split()
        records = json.loads(run(["docker", "inspect", *ids], check=True).stdout) if ids else []
        services = {item.get("Config", {}).get("Labels", {}).get("com.docker.compose.service") for item in records}
        services.discard(None)
        if services != inventory or not set(target_map).issubset(inventory):
            raise RuntimeError("Application project inventory does not exactly match its configured acceptance inventory")
    found = {}
    for service in target_map:
        result = run(["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={project}",
                      "--filter", f"label=com.docker.compose.service={service}"])
        ids = result.stdout.split() if result.returncode == 0 else []
        if len(ids) != 1:
            raise RuntimeError(f"Expected exactly one running {service} container in the configured application project")
        record = json.loads(run(["docker", "inspect", ids[0]], check=True).stdout)[0]
        labels = record.get("Config", {}).get("Labels") or {}
        if (labels.get("com.docker.compose.project") != project
                or labels.get("com.docker.compose.service") != service
                or record.get("State", {}).get("Status") != "running"):
            raise RuntimeError(f"Application target identity or state check failed for {service}")
        found[service] = ids[0]
    return found


def connect_application_targets():
    if not application_scraping_enabled():
        return {"status": "DISABLED"}
    for name in ("streaming-monitoring-oidc-client-secret", "streaming-agent-metrics-token"):
        path = ROOT / "secrets" / name
        try:
            expected_uid = int(monitoring_settings().get("MONITORING_ACCEPTANCE_CREDENTIAL_OWNER_UID", "0"))
        except ValueError as error:
            raise RuntimeError("Configured monitoring credential owner UID is invalid") from error
        if (not path.is_file() or path.stat().st_uid != expected_uid or path.stat().st_size == 0
                or stat.S_IMODE(path.stat().st_mode) not in (0o400, 0o440)):
            raise RuntimeError(f"Protected application scrape credential is missing or has unsafe permissions: {name}")
    targets = application_target_containers()
    target_map = configured_application_targets()
    network = network_members(application_network_name())
    if network.get("Internal") is not True:
        raise RuntimeError("Application scrape network must be internal")
    expected = {container_id[:12] for container_id in compose_container_ids("prometheus")}
    members = network_container_ids(network)
    unexpected = set(members) - expected - set(targets.values())
    if unexpected:
        raise RuntimeError("Application scrape network contains an unrelated container")
    for service, container_id in targets.items():
        current = network_container_ids(network_members(application_network_name()))
        if container_id not in current:
            run(["docker", "network", "connect", "--alias", target_map[service],
                 application_network_name(), container_id], check=True)
        else:
            inspected = json.loads(run(["docker", "inspect", container_id], check=True).stdout)[0]
            net_record = inspected.get("NetworkSettings", {}).get("Networks", {}).get(application_network_name(), {})
            if target_map[service] not in (net_record.get("Aliases") or []):
                raise RuntimeError(f"Existing application network alias is invalid for {service}")
    prom_ids = compose_container_ids("prometheus")
    if len(prom_ids) != 1:
        raise RuntimeError("Expected exactly one independent Prometheus container")
    checked = run(["docker", "exec", prom_ids[0], "promtool", "check", "config", "/etc/prometheus/prometheus.yml"])
    if checked.returncode:
        raise RuntimeError("Prometheus rejected the application scrape configuration")
    return {"status": "PASS", "project": application_project(), "network": application_network_name(),
            "targets": sorted(configured_application_targets())}


def rollback_application_targets():
    network = run(["docker", "network", "inspect", application_network_name()])
    if network.returncode == 0:
        rows = json.loads(network.stdout)
        members = rows[0].get("Containers") or {} if len(rows) == 1 else {}
        for container_id in list(members):
            inspected = json.loads(run(["docker", "inspect", container_id], check=True).stdout)[0]
            labels = inspected.get("Config", {}).get("Labels") or {}
            if labels.get("com.docker.compose.project") == application_project():
                run(["docker", "network", "disconnect", application_network_name(), container_id], check=True)
    return {"status": "PASS", "application_network": "detached"}


def compose_container_ids(service):
    result = compose("ps", "-q", service)
    if result.returncode:
        raise RuntimeError(f"Unable to inspect monitoring service {service}")
    return result.stdout.split()


def network_members(name):
    result = run(["docker", "network", "inspect", name], check=True)
    rows = json.loads(result.stdout)
    if len(rows) != 1:
        raise RuntimeError(f"Expected one project network named {name}")
    return rows[0]


def network_container_ids(network):
    return {container_id[:12] for container_id in (network.get("Containers") or {})}


def volume_snapshot():
    result = run(["docker", "volume", "ls", "-q", "--filter", f"label=com.docker.compose.project={PROJECT}"])
    if result.returncode:
        raise RuntimeError("Unable to enumerate monitoring project volumes")
    names = sorted(result.stdout.split())
    return names


def persistent_volume_snapshot():
    names = (
        "streaming-monitoring_streaming-monitoring-prometheus-data",
        "streaming-monitoring_streaming-monitoring-grafana-data",
    )
    result = run(["docker", "volume", "inspect", *names], check=True)
    rows = json.loads(result.stdout)
    return {item["Name"]: {"created_at": item.get("CreatedAt"), "mountpoint": item.get("Mountpoint")}
            for item in rows}


def docker_api_runtime_probe():
    collector_ids = compose_container_ids("docker-container-exporter")
    if len(collector_ids) != 1:
        raise RuntimeError("Expected one running Docker metrics collector")
    probe = r'''import json, urllib.error, urllib.request
base="http://docker-api-filter:2376/v1.44"
def request(path, method="GET"):
    req=urllib.request.Request(base+path, method=method)
    try:
        with urllib.request.urlopen(req, timeout=8) as response:
            body=response.read()
            return response.status, body
    except urllib.error.HTTPError as error:
        return error.code, error.read()
code, body=request("/containers/json?all=0")
assert code==200, "allowed container listing did not return 200"
items=json.loads(body)
assert items and all(set(item)=={"Id","Names","Labels"} for item in items), "unexpected metadata fields"
apps=[item for item in items if item["Labels"].get("com.docker.compose.project")=="phase426b-imac18-2"]
assert len(apps)==13, "expected 13 allowlisted Streaming containers"
assert all(set(item["Labels"])=={"com.docker.compose.project","com.docker.compose.service"} for item in items), "sensitive or arbitrary labels exposed"
assert all(set(item["Labels"].values()) for item in items), "incomplete container identity"
stats_ok=0
for item in apps:
    status, raw=request("/containers/"+item["Id"]+"/stats?stream=false")
    assert status==200, "allowed stats request was rejected"
    stats=json.loads(raw)
    assert isinstance(stats.get("cpu_stats"),dict) and isinstance(stats.get("memory_stats"),dict), "CPU/memory stats missing"
    assert isinstance(stats.get("networks"),dict), "network stats missing"
    stats_ok+=1
cid=apps[0]["Id"]
denied=[
 ("GET", "/containers/"+cid+"/json"),
 ("GET", "/containers/"+cid+"/logs?stdout=1"),
 ("GET", "/containers/json?all=1"),
 ("GET", "/containers/"+cid+"/stats?stream=true"),
 ("GET", "/secrets"), ("GET", "/volumes"), ("GET", "/images/json"),
 ("POST", "/containers/create"),
 ("POST", "/containers/"+cid+"/exec"),
 ("POST", "/exec/"+"0"*64+"/start"),
 ("POST", "/containers/"+cid+"/start"),
 ("PATCH", "/containers/"+cid+""),
 ("PUT", "/containers/"+cid+"/archive?path=/"),
 ("DELETE", "/containers/"+cid+""),
]
codes=[request(path,method)[0] for method,path in denied]
assert all(status==403 for status in codes), "one or more forbidden Docker operations were not rejected"
assert all(code==403 for code in [request("/containers/"+"f"*64+"/stats?stream=false")[0]]), "unknown container stats were not rejected"
print(json.dumps({"status":"PASS","listed_containers":len(items),"streaming_containers":len(apps),"stats_success":stats_ok,"sensitive_fields_exposed":0,"denied_operations":len(denied)+1,"all_denied_http_403":True},sort_keys=True))
'''
    result = run(["docker", "exec", collector_ids[0], "python", "-c", probe], timeout=180)
    if result.returncode:
        raise RuntimeError("Runtime Docker API filter probe failed; details withheld to avoid exposing response metadata")
    try:
        summary = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError("Runtime Docker API filter probe returned invalid sanitized evidence") from error
    if summary.get("status") != "PASS":
        raise RuntimeError("Runtime Docker API filter probe did not pass")
    return summary


def camera_telemetry_baseline():
    baseline = {"containers": app_snapshot(), "mediamtx": mediamtx_snapshot()}
    if not baseline["mediamtx"].get("ready_paths") or not baseline["mediamtx"].get("rtsp_sessions"):
        raise RuntimeError("No active MediaMTX path/session is available for dashboard acceptance")
    write_json(ROOT / "state/camera-telemetry-baseline.json", baseline)
    return {"status": "PASS", "streaming_containers": len(baseline["containers"]),
            "ready_paths": baseline["mediamtx"]["ready_paths"],
            "rtsp_sessions": baseline["mediamtx"]["rtsp_sessions"]}


def camera_telemetry_acceptance():
    baseline_path = ROOT / "state/camera-telemetry-baseline.json"
    if not baseline_path.is_file():
        raise RuntimeError("Camera Telemetry deployment baseline is missing")
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    monitoring = {row["service"]: row for row in service_status()}
    if any(monitoring.get(name, {}).get("state") != "running"
           or monitoring[name].get("health") != "healthy" for name in ("prometheus", "grafana")):
        raise RuntimeError("Prometheus and Grafana must be healthy before dashboard acceptance")
    secrets_dir = ROOT / "secrets"
    prom_password = (secrets_dir / "prometheus-operator-password").read_text(encoding="utf-8").strip()
    grafana_password = (secrets_dir / "grafana-admin-password").read_text(encoding="utf-8").strip()
    unauth_status, _ = request_json(PROM_URL + "/api/v1/targets")
    auth_status, target_body = request_json(PROM_URL + "/api/v1/targets", ("operator", prom_password))
    active_targets = target_body.get("data", {}).get("activeTargets", [])
    media_up = any(item.get("labels", {}).get("job") == "mediamtx" and item.get("health") == "up"
                   for item in active_targets)
    if unauth_status != 401 or auth_status != 200 or not media_up:
        raise RuntimeError("Authenticated Prometheus access or MediaMTX scrape target failed")

    def query(query_text):
        return prom_query(query_text, prom_password)

    ready_status, ready = query('paths{job="mediamtx",state="ready"}')
    ready_rows = ready if ready_status == 200 else []
    canonical_paths, legacy_paths, owner_matches = 0, 0, 0
    active_camera_ids = set()
    pg_ids = run(["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={APP_PROJECT}",
                  "--filter", "label=com.docker.compose.service=streaming-postgres"])
    pg_containers = pg_ids.stdout.split() if pg_ids.returncode == 0 else []
    if len(pg_containers) != 1:
        raise RuntimeError("Unable to identify the existing Streaming PostgreSQL container for read-only path ownership validation")
    path_regex = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\Z")
    for row in ready_rows:
        path = row.get("metric", {}).get("name", "")
        parts = path.split("/")
        if len(parts) == 2 and all(path_regex.fullmatch(item) for item in parts):
            tenant_id, camera_id = parts
            active_camera_ids.add(camera_id)
            sql = ("SELECT EXISTS(SELECT 1 FROM cameras WHERE id = '" + camera_id
                   + "'::uuid AND tenant_id = '" + tenant_id + "'::uuid);\n")
            canonical_paths += 1
        elif len(parts) == 1 and path_regex.fullmatch(parts[0]):
            camera_id = parts[0]
            active_camera_ids.add(camera_id)
            sql = "SELECT EXISTS(SELECT 1 FROM cameras WHERE id = '" + camera_id + "'::uuid);\n"
            legacy_paths += 1
        else:
            continue
        db_result = run(["docker", "exec", "-i", pg_containers[0], "sh", "-c",
                         'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -AtX'],
                        timeout=20, input_text=sql)
        if db_result.returncode:
            raise RuntimeError("Read-only camera ownership lookup failed; query output withheld")
        owner_matches += db_result.stdout.strip() == "t"

    selector = 'job="mediamtx",name=~"^([0-9a-fA-F-]{36}/)?[0-9a-fA-F-]{36}$"'
    metrics = {}
    for metric_name in ("paths", "paths_bytes_received", "paths_bytes_sent"):
        code, series = query(f"{metric_name}{{{selector}}}")
        # Keep evidence to names/counts; never serialize path labels or values.
        metrics[metric_name] = {"http": code, "series": len(series),
                                "nonzero": sum(float(item.get("value", [0, 0])[1]) > 0 for item in series)}
    if not ready_rows or ready_status != 200:
        raise RuntimeError("No ready MediaMTX path series were returned")
    ready_names = {row.get("metric", {}).get("name") for row in ready_rows}
    for metric_name in ("paths_bytes_received", "paths_bytes_sent"):
        code, series = query(f"{metric_name}{{{selector}}}")
        names = {item.get("metric", {}).get("name") for item in series}
        metrics[metric_name]["ready_path_matches"] = len(ready_names & names)

    bitrate_queries = {}
    for metric_name, direction in (("paths_bytes_received", "incoming"), ("paths_bytes_sent", "outgoing")):
        for window, fn in (("rate_5m", "rate"), ("selected_15m", "increase"), ("daily_1d", "increase")):
            interval = {"rate_5m": "5m", "selected_15m": "15m", "daily_1d": "1d"}[window]
            code, series = query(f"{fn}({metric_name}{{{selector}}}[{interval}])")
            bitrate_queries[f"{direction}_{window}"] = {"http": code, "series": len(series)}
    camera_ids_regex = r"[0-9a-fA-F-]{36}"
    dashboard_queries = {}
    for camera_index, camera_id in enumerate(sorted(active_camera_ids), start=1):
        path_match = f"^({camera_ids_regex}/)?{camera_id}$"
        label_regex = f"^({camera_ids_regex}/)?({camera_ids_regex})$"
        availability = (
            f'max by(camera_id) (label_replace(paths{{job="mediamtx",state="ready",name=~"{path_match}"}}, '
            f'"camera_id", "$2", "name", "{label_regex}")) or on(camera_id) '
            f'(0 * max by(camera_id) (label_replace(last_over_time(paths_bytes_received{{job="mediamtx",'
            f'name=~"{path_match}"}}[30d]), "camera_id", "$2", "name", "{label_regex}")))'
        )
        code, series = query(availability)
        camera_key = f"camera_{camera_index}"
        dashboard_queries[f"{camera_key}:availability"] = {"http": code, "series": len(series)}
        for metric_name, direction in (("paths_bytes_received", "incoming"), ("paths_bytes_sent", "outgoing")):
            raw = f'{metric_name}{{job="mediamtx",name=~"{path_match}"}}'
            def labelled(expression):
                return f'label_replace({expression}, "camera_id", "$2", "name", "{label_regex}")'
            queries = {
                f"{direction}_rate_5m": f"8 * sum by(camera_id) ({labelled(f'rate({raw}[5m])')})",
                f"{direction}_selected_15m": f"sum by(camera_id) ({labelled(f'increase({raw}[15m])')})",
                f"{direction}_daily_1d": f"sum by(camera_id) ({labelled(f'increase({raw}[1d])')})",
            }
            for check_name, expression in queries.items():
                code, series = query(expression)
                dashboard_queries[f"{camera_key}:{check_name}"] = {"http": code, "series": len(series)}
    readers_status, readers = query('paths_readers{job="mediamtx"}')
    sessions_status, sessions = query('rtsp_sessions{job="mediamtx"}')
    session_path_labels = sum("path" in item.get("metric", {}) for item in sessions)

    telemetry_queries = {
        "ffmpeg_cpu": 'video_ingest_camera_process_cpu_utilization_ratio{job="video-ingest-agent"}',
        "ffmpeg_rss": 'video_ingest_camera_process_resident_memory_bytes{job="video-ingest-agent"}',
        "ffmpeg_uptime": 'video_ingest_camera_process_uptime_seconds{job="video-ingest-agent"}',
        "ffmpeg_running": 'video_ingest_camera_process_running{job="video-ingest-agent"}',
        "ffmpeg_progress": 'video_ingest_camera_last_progress_timestamp_seconds{job="video-ingest-agent"}',
        "published_output": 'video_ingest_camera_published_output_ready{job="video-ingest-agent"}',
        "ffmpeg_restarts": 'video_ingest_camera_process_restarts_total{job="video-ingest-agent"}',
        "ffmpeg_failed_starts": 'video_ingest_camera_process_failed_starts_total{job="video-ingest-agent"}',
        "ffmpeg_exit_reasons": 'video_ingest_camera_process_exits_total{job="video-ingest-agent"}',
        "authorized_playback_sessions": 'streaming_playback_authorized_sessions',
        "application_served_bytes": 'streaming_playback_application_served_bytes_total',
    }
    telemetry = {}
    for name, expression in telemetry_queries.items():
        code, series = query(expression)
        values = []
        for item in series:
            try:
                values.append(float(item["value"][1]))
            except (KeyError, IndexError, TypeError, ValueError):
                continue
        telemetry[name] = {"http": code, "series": len(series), "positive_series": sum(value > 0 for value in values)}

    dashboard_path = ROOT / "grafana/dashboards/infrastructure/streaming-camera-telemetry.json"
    local_dashboard = json.loads(dashboard_path.read_text(encoding="utf-8"))
    if local_dashboard.get("uid") != "streaming-camera-telemetry":
        raise RuntimeError("Camera Telemetry dashboard file has an unexpected UID")
    dashboard_code, dashboard_body = -1, {}
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        dashboard_code, dashboard_body = request_json(
            GRAFANA_URL + "/api/dashboards/uid/streaming-camera-telemetry", ("admin", grafana_password))
        if dashboard_code == 200:
            break
        time.sleep(5)
    dashboard = dashboard_body.get("dashboard", {})
    provisioned = dashboard_code == 200 and dashboard.get("uid") == "streaming-camera-telemetry" \
        and dashboard_body.get("meta", {}).get("provisioned") is True
    datasource_code, datasource = request_json(
        GRAFANA_URL + "/api/datasources/uid/prometheus/health", ("admin", grafana_password))
    checks = {
        "prometheus_auth_and_target": "PASS",
        "active_path_and_owner_mapping": "PASS" if (ready_rows and owner_matches == len(ready_rows)
                                                       and canonical_paths + legacy_paths == len(ready_rows)) else "FAIL",
        "path_ingress_egress_counters": "PASS" if all(metrics[name]["http"] == 200
                                                        and metrics[name]["ready_path_matches"] == len(ready_rows)
                                                        for name in ("paths_bytes_received", "paths_bytes_sent")) else "FAIL",
        "counter_rate_and_increase_queries": "PASS" if all(item["http"] == 200 and item["series"]
                                                              for item in bitrate_queries.values()) else "FAIL",
        "camera_dashboard_promql": "PASS" if dashboard_queries and all(item["http"] == 200 and item["series"]
                                                                          for item in dashboard_queries.values()) else "FAIL",
        "agent_ffmpeg_and_playback_telemetry": "PASS" if camera_telemetry_agent_playback_ok(telemetry) else "FAIL",
        "grafana_datasource": "PASS" if datasource_code == 200 and datasource.get("status") == "OK" else "FAIL",
        "provisioned_dashboard": "PASS" if provisioned else "FAIL",
    }
    app_after = app_snapshot()
    video_after = mediamtx_snapshot()
    app_preserved = app_after == baseline.get("containers")
    video_preserved = bool(video_after.get("ready_paths") and video_after.get("rtsp_sessions"))
    checks["application_containers_unchanged"] = "PASS" if app_preserved else "FAIL"
    checks["active_stream_continues"] = "PASS" if video_preserved else "FAIL"
    evidence = {
        "status": "PASS" if all(value == "PASS" for value in checks.values()) else "FAIL",
        "host": "iMac18-2",
        "checks": checks,
        "prometheus_unauthenticated_http": unauth_status,
        "active_paths": {"ready": len(ready_rows), "canonical_tenant_camera_paths": canonical_paths,
                         "legacy_camera_only_paths": legacy_paths, "database_owner_matches": owner_matches},
        "path_metrics": metrics,
        "calculated_traffic_queries": bitrate_queries,
        "camera_dashboard_query_results": dashboard_queries,
        "agent_ffmpeg_playback_metrics": telemetry,
        "readers": {"paths_readers_http": readers_status, "paths_readers_series": len(readers),
                    "rtsp_sessions_series": len(sessions), "rtsp_sessions_with_path_label": session_path_labels,
                    "per_camera_reader_count_supported": bool(readers) or bool(session_path_labels)},
        "grafana": {"dashboard_http": dashboard_code, "provisioned": provisioned,
                    "datasource_http": datasource_code, "datasource_status": datasource.get("status")},
        "application_containers_unchanged": app_preserved,
        "stream_before": baseline.get("mediamtx"),
        "stream_after": video_after,
    }
    write_json(ROOT / "state/camera-telemetry-acceptance.json", evidence)
    return evidence


def camera_telemetry_agent_playback_ok(telemetry):
    required_series = (
        "ffmpeg_cpu", "ffmpeg_rss", "ffmpeg_uptime", "ffmpeg_running",
        "ffmpeg_progress", "published_output",
    )
    optional_event_series = (
        "ffmpeg_restarts", "ffmpeg_failed_starts", "ffmpeg_exit_reasons",
        "authorized_playback_sessions", "application_served_bytes",
    )
    if any(telemetry[name]["http"] != 200 or not telemetry[name]["series"] for name in required_series):
        return False
    if any(telemetry[name]["http"] != 200 for name in optional_event_series):
        return False
    return all(telemetry[name]["positive_series"] > 0 for name in ("ffmpeg_rss", "ffmpeg_running"))


def security_rollout():
    # Preserve the already-running shared network's mode. Recreating it would
    # restart unrelated monitoring services, so the rollout only updates the
    # dedicated Docker API and collector networks.
    current_monitoring_net = run(["docker", "network", "inspect", "streaming-monitoring-net"])
    if current_monitoring_net.returncode:
        raise RuntimeError("Existing streaming-monitoring-net was not found; rollout stopped")
    parsed_monitoring_net = json.loads(current_monitoring_net.stdout)
    if len(parsed_monitoring_net) != 1:
        raise RuntimeError("Expected exactly one existing streaming-monitoring-net")
    monitoring_net_internal = bool(parsed_monitoring_net[0].get("Internal"))
    compose_env = {"MONITORING_NETWORK_INTERNAL": str(monitoring_net_internal).lower()}
    # Validate quietly before any service or network reconciliation.
    compose("config", "--quiet", timeout=120, check=True, env=compose_env)
    apps_before = app_snapshot()
    video_before = mediamtx_snapshot()
    volumes_before = volume_snapshot()
    if not all(name in volumes_before for name in (
            "streaming-monitoring_streaming-monitoring-prometheus-data",
            "streaming-monitoring_streaming-monitoring-grafana-data")):
        raise RuntimeError("Expected Prometheus and Grafana persistent volumes are missing; rollout stopped")
    unaffected = ("prometheus", "grafana", "node-exporter", "cadvisor")
    ids_before = {name: compose_container_ids(name) for name in unaffected + ("docker-api-proxy",)}
    if any(len(ids_before[name]) != 1 for name in ids_before):
        raise RuntimeError("An existing monitoring service is missing; rollout stopped")
    # Both services use the already-present pinned Python image. Never pull or rebuild here.
    image = "python:3.13.11-alpine3.23@sha256:0d8324e4e3453ec8586b886b95e8fc901689f936c413fdf6ae7d93a32a95956e"
    image_check = run(["docker", "image", "inspect", image, "--format", "{{.Os}}/{{.Architecture}}"])
    if image_check.returncode or image_check.stdout.strip() != "linux/amd64":
        raise RuntimeError("Pinned linux/amd64 Python image is unavailable locally; no pull was attempted")
    compose("up", "-d", "--no-deps", "--pull", "never", "docker-api-proxy", "docker-api-filter",
            "docker-container-exporter", timeout=240, check=True, env=compose_env)
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        rows = service_status()
        wanted = {"docker-api-proxy", "docker-api-filter", "docker-container-exporter"}
        ready = {row["service"] for row in rows if row["service"] in wanted
                 and row["state"] == "running" and row["health"] == "healthy"}
        if ready == wanted:
            break
        time.sleep(5)
    else:
        raise RuntimeError("Docker API proxy, filter and collector did not become healthy")

    proxy_ids = compose_container_ids("docker-api-proxy")
    filter_ids = compose_container_ids("docker-api-filter")
    exporter_ids = compose_container_ids("docker-container-exporter")
    api_net = network_members("streaming-monitoring-docker-api")
    collector_net = network_members("streaming-monitoring-docker-collector")
    api_members = network_container_ids(api_net)
    collector_members = network_container_ids(collector_net)
    network_scope = (api_net.get("Internal") is True and collector_net.get("Internal") is True
                     and api_members == set(proxy_ids + filter_ids)
                     and collector_members == set(filter_ids + exporter_ids))
    if not network_scope:
        raise RuntimeError("Docker API network membership is not restricted to proxy/filter and filter/collector")
    api_probe = docker_api_runtime_probe()
    # Recheck application identity, restart counts, health and active MediaMTX sessions immediately after rollout.
    apps_after = app_snapshot()
    video_after = mediamtx_snapshot()
    volumes_after = volume_snapshot()
    if apps_after != apps_before:
        raise RuntimeError("Streaming application container IDs, restart counts or health changed during rollout")
    if volumes_after != volumes_before:
        raise RuntimeError("Monitoring volume set changed during rollout")
    if not (video_before.get("ready_paths") and video_after.get("ready_paths")
            and video_before.get("rtsp_sessions") and video_after.get("rtsp_sessions")):
        raise RuntimeError("MediaMTX ready paths or active RTSP sessions were not present before and after rollout")
    unaffected_after = {name: compose_container_ids(name) for name in unaffected}
    if any(unaffected_after[name] != ids_before[name] for name in unaffected):
        raise RuntimeError("An unaffected monitoring service was recreated")
    if compose_container_ids("docker-api-proxy") != proxy_ids:
        raise RuntimeError("The existing Docker API proxy container was unexpectedly recreated")
    # The full functional acceptance is read-only and checks Grafana dashboards, targets, and all 13 app metrics.
    functional = acceptance()
    evidence = {
        "status": "PASS" if functional.get("overall") == "PASS" else "FAIL",
        "docker_api_runtime": api_probe,
        "network_scope": {"status": "PASS", "api_internal": api_net.get("Internal"),
                          "api_members": len(api_members), "collector_internal": collector_net.get("Internal"),
                          "collector_members": len(collector_members), "exporter_on_api_network": bool(set(exporter_ids) & api_members),
                          "existing_monitoring_network_internal_preserved": monitoring_net_internal},
        "unaffected_monitoring_ids_preserved": True,
        "application_ids_restarts_health_preserved": True,
        "monitoring_volumes_preserved": True,
        "video_before": video_before,
        "video_after": video_after,
        "functional_acceptance": functional,
    }
    write_json(ROOT / "state/docker-api-security-rollout.json", evidence)
    return evidence


def app_snapshot():
    ids_result = run(["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={APP_PROJECT}"])
    if ids_result.returncode:
        raise RuntimeError("Unable to enumerate the existing Streaming containers")
    ids = ids_result.stdout.split()
    if len(ids) != APP_SERVICES:
        raise RuntimeError(f"Expected {APP_SERVICES} existing Streaming containers; found {len(ids)}")
    inspected = run(["docker", "inspect", *ids], check=True)
    containers = {}
    for item in json.loads(inspected.stdout):
        labels = item.get("Config", {}).get("Labels") or {}
        if labels.get("com.docker.compose.project") != APP_PROJECT:
            continue
        state = item.get("State", {})
        health = state.get("Health", {}).get("Status", "no-healthcheck")
        service = labels.get("com.docker.compose.service", item.get("Name", "").lstrip("/"))
        containers[service] = {
            "id": item.get("Id"), "restart_count": item.get("RestartCount"),
            "state": state.get("Status"), "health": health,
        }
    if set(containers) != APPLICATION_SERVICES or any(v["state"] != "running" for v in containers.values()):
        raise RuntimeError("Existing Streaming containers are not all running")
    return containers


def mediamtx_snapshot():
    ids = run(["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={APP_PROJECT}",
               "--filter", "label=com.docker.compose.service=mediamtx"])
    if ids.returncode or len(ids.stdout.split()) != 1:
        raise RuntimeError("Unable to identify the existing MediaMTX container")
    item = json.loads(run(["docker", "inspect", ids.stdout.strip()], check=True).stdout)[0]
    addresses = []
    for network in item.get("NetworkSettings", {}).get("Networks", {}).values():
        address = network.get("IPAddress")
        if address:
            addresses.append(address)
    metrics = None
    for address in addresses:
        try:
            with urllib.request.urlopen(f"http://{address}:9998/metrics", timeout=3) as response:
                metrics = response.read().decode("utf-8", "replace")
                break
        except (urllib.error.URLError, TimeoutError, OSError):
            continue
    if metrics is None:
        raise RuntimeError("MediaMTX metrics endpoint was not reachable on its existing private network")
    def metric_sum(prefix):
        values = []
        for line in metrics.splitlines():
            if re.match(rf"^{re.escape(prefix)}(?:\{{|\s)", line):
                try:
                    values.append(float(line.split()[-1]))
                except (ValueError, IndexError):
                    continue
        return sum(values) if values else None
    return {"ready_paths": metric_sum("paths"), "rtsp_sessions": metric_sum("rtsp_sessions")}


def write_json(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    path.chmod(0o600)


def file_tree_hash(*roots):
    digest = hashlib.sha256()
    for root in roots:
        files = [root] if root.is_file() else sorted(item for item in root.rglob("*") if item.is_file())
        for path in files:
            digest.update(str(path.relative_to(ROOT)).encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


def stored_hash(name):
    path = ROOT / "state" / f"{name}.sha256"
    return path.read_text(encoding="ascii").strip() if path.exists() else ""


def save_hash(name, value):
    path = ROOT / "state" / f"{name}.sha256"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(value + "\n", encoding="ascii")
    path.chmod(0o600)


def baseline_check(record=False):
    current = {"containers": app_snapshot(), "mediamtx": mediamtx_snapshot()}
    if BASELINE.exists():
        previous = json.loads(BASELINE.read_text(encoding="utf-8"))
        if current["containers"] != previous["containers"]:
            raise RuntimeError("Existing Streaming container identity, restart count, health or state changed")
        old_media, new_media = previous["mediamtx"], current["mediamtx"]
        if (old_media.get("ready_paths") or 0) > (new_media.get("ready_paths") or 0):
            raise RuntimeError("MediaMTX ready path count decreased during monitoring operation")
        if (old_media.get("rtsp_sessions") or 0) > 0 and (new_media.get("rtsp_sessions") or 0) <= 0:
            raise RuntimeError("MediaMTX lost all previously active RTSP sessions during monitoring operation")
    elif record:
        write_json(BASELINE, current)
    else:
        raise RuntimeError("Pre-deployment application baseline is missing")
    return current


def refresh_application_baseline():
    first = {"containers": app_snapshot(), "mediamtx": mediamtx_snapshot()}
    second = {"containers": app_snapshot(), "mediamtx": mediamtx_snapshot()}
    if first != second:
        raise RuntimeError("Application containers or MediaMTX changed while capturing the monitoring baseline")
    if not first["mediamtx"].get("ready_paths") or not first["mediamtx"].get("rtsp_sessions"):
        raise RuntimeError("A stable active MediaMTX path and RTSP session are required for a new monitoring baseline")
    archived = None
    if BASELINE.exists():
        archived = ROOT / "state" / f"application-baseline-prior-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.json"
        if archived.exists():
            raise RuntimeError("The timestamped prior application baseline archive already exists")
        archived.write_bytes(BASELINE.read_bytes())
        archived.chmod(0o600)
    write_json(BASELINE, first)
    return {"status": "PASS", "application_services": len(first["containers"]),
            "active_media_paths": first["mediamtx"]["ready_paths"],
            "active_rtsp_sessions": first["mediamtx"]["rtsp_sessions"],
            "prior_baseline_archived": archived.name if archived else None}


def preflight(record_baseline=True):
    config = compose("config", "--quiet")
    if config.returncode:
        raise RuntimeError("Quiet Compose validation failed")
    bridge_ip = "10.253.240.1"
    subnet = ipaddress.ip_network("10.253.240.0/24", strict=True)
    application_subnet = ipaddress.ip_network(
        monitoring_settings().get("MONITORING_APPLICATION_SUBNET", "10.253.241.0/24"), strict=True)
    networks = run(["docker", "network", "ls", "-q"], check=True).stdout.split()
    own_bridge = None
    own_application_bridge = None
    if networks:
        all_networks = json.loads(run(["docker", "network", "inspect", *networks], check=True).stdout)
        conflicts = []
        for network in all_networks:
            if network.get("Name") == "streaming-monitoring-net":
                own_subnets = [entry.get("Subnet") for entry in network.get("IPAM", {}).get("Config", []) or []]
                if str(subnet) not in own_subnets:
                    raise RuntimeError("Existing monitoring network has an unexpected subnet")
                own_bridge = "br-" + network.get("Id", "")[:12]
                continue
            if network.get("Name") == application_network_name():
                application_ranges = [entry.get("Subnet") for entry in network.get("IPAM", {}).get("Config", []) or []]
                if str(application_subnet) not in application_ranges or network.get("Internal") is not True:
                    raise RuntimeError("Existing application monitoring network has unexpected isolation settings")
                own_application_bridge = "br-" + network.get("Id", "")[:12]
                continue
            for entry in network.get("IPAM", {}).get("Config", []) or []:
                value = entry.get("Subnet")
                if value:
                    parsed = ipaddress.ip_network(value, strict=False)
                    if parsed.overlaps(subnet) or parsed.overlaps(application_subnet):
                        conflicts.append(f"{network.get('Name')}:{value}")
        if conflicts:
            raise RuntimeError("Monitoring subnet overlaps an existing Docker network: " + ", ".join(conflicts))
        if not any(network.get("Name") == "phase426b-imac18-2_default" for network in all_networks):
            raise RuntimeError("The existing Streaming network required for MediaMTX metrics is unavailable")
    route = run(["ip", "-json", "route"])
    if route.returncode:
        raise RuntimeError("Unable to inspect host routes")
    for item in json.loads(route.stdout):
        destination = item.get("dst")
        if destination:
            try:
                route_network = ipaddress.ip_network(destination, strict=False)
            except ValueError:
                continue
            if route_network.overlaps(subnet) or route_network.overlaps(application_subnet):
                own_route = ((str(route_network) == str(subnet) and own_bridge and item.get("dev") == own_bridge)
                             or (str(route_network) == str(application_subnet) and own_application_bridge
                                 and item.get("dev") == own_application_bridge))
                if not own_route:
                    raise RuntimeError(f"Monitoring subnet overlaps host route {destination}")
    for port in (3000, 9090):
        sock = socket.socket()
        try:
            sock.bind(("127.0.0.1", port))
        except OSError as error:
            own_ids = run(["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={PROJECT}"])
            owned = False
            if own_ids.returncode == 0 and own_ids.stdout.split():
                inspected = json.loads(run(["docker", "inspect", *own_ids.stdout.split()], check=True).stdout)
                expected_service = "grafana" if port == 3000 else "prometheus"
                for item in inspected:
                    labels = item.get("Config", {}).get("Labels") or {}
                    if labels.get("com.docker.compose.service") != expected_service:
                        continue
                    bindings = item.get("NetworkSettings", {}).get("Ports", {}) or {}
                    target = "3000/tcp" if port == 3000 else "9090/tcp"
                    owned = any(entry.get("HostIp") == "127.0.0.1" and int(entry.get("HostPort", "0")) == port
                                for entry in bindings.get(target, []) or [])
            if not owned:
                raise RuntimeError(f"Loopback monitoring port {port} is unavailable ({error.__class__.__name__})") from None
        finally:
            sock.close()
    # The exporter binds the private Docker bridge gateway; detect wildcard or exact listeners.
    listeners = run(["ss", "-H", "-ltn"])
    if listeners.returncode:
        raise RuntimeError("Unable to inspect TCP listeners")
    for line in listeners.stdout.splitlines():
        local = line.split()[-1]
        if local.endswith(":9100") and (local.split(":", 1)[0] in {"0.0.0.0", "*", bridge_ip} or local.startswith("[::]:")):
            raise RuntimeError("Host listener conflicts with the private Node Exporter port 9100")
    app_snapshot_value = baseline_check(record=record_baseline)
    return {"status": "PASS", "compose_config": "PASS", "app_containers": len(app_snapshot_value["containers"]),
            "subnet": str(subnet), "application_subnet": str(application_subnet),
            "loopback_ports": [3000, 9090], "node_exporter_bind": f"{bridge_ip}:9100"}


def image_platforms():
    result = {}
    for image in IMAGES:
        inspected = run(["docker", "image", "inspect", image, "--format", "{{.Os}}/{{.Architecture}}"])
        if inspected.returncode or inspected.stdout.strip() != "linux/amd64":
            raise RuntimeError("A digest-pinned monitoring image is unavailable or is not linux/amd64")
        result[image.split("@", 1)[0]] = inspected.stdout.strip()
    return result


def deploy():
    preflight(record_baseline=True)
    for image in IMAGES:
        existing = run(["docker", "image", "inspect", image])
        if existing.returncode:
            run(["docker", "pull", "--platform", "linux/amd64", image], timeout=1200, check=True)
    platforms = image_platforms()
    run(["docker", "compose", "--project-name", PROJECT, "--env-file", str(ROOT / "monitoring.env"),
         "--file", str(ROOT / "docker-compose.imac-monitoring.yml"), "up", "-d", "--no-deps", "--pull", "never",
         *MONITOR_SERVICES], timeout=600, check=True)
    application_result = connect_application_targets()
    filter_hash = file_tree_hash(ROOT / "docker-api-filter.py")
    previous_filter_hash = stored_hash("docker-api-filter")
    if previous_filter_hash and previous_filter_hash != filter_hash:
        compose("restart", "docker-api-filter", timeout=180, check=True)
    save_hash("docker-api-filter", filter_hash)
    prom_hash = file_tree_hash(ROOT / "prometheus.yml")
    prom_password = (ROOT / "secrets/prometheus-operator-password").read_text(encoding="utf-8").strip()
    target_code, loaded_targets = prom_query('up{job="docker-containers"}', prom_password)
    if stored_hash("prometheus-config") != prom_hash or target_code != 200 or not loaded_targets:
        compose("restart", "prometheus", timeout=180, check=True)
        save_hash("prometheus-config", prom_hash)
    exporter_hash = file_tree_hash(ROOT / "docker-container-exporter.py")
    if stored_hash("docker-container-exporter") != exporter_hash:
        compose("restart", "docker-container-exporter", timeout=180, check=True)
        save_hash("docker-container-exporter", exporter_hash)
    grafana_hash = file_tree_hash(ROOT / "grafana/provisioning", ROOT / "grafana/dashboards")
    if stored_hash("grafana-provisioning") != grafana_hash:
        compose("restart", "grafana", timeout=180, check=True)
        save_hash("grafana-provisioning", grafana_hash)
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        rows = service_status()
        if len(rows) == len(MONITOR_SERVICES) and all(
                row["state"] == "running" and (row["service"] == "node-exporter" or row["health"] == "healthy")
                for row in rows):
            break
        time.sleep(5)
    else:
        raise RuntimeError("Monitoring services did not become healthy within five minutes")
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        code, exporter_up = prom_query('up{job="docker-containers"}', prom_password)
        if code == 200 and exporter_up and all(float(item.get("value", [0, 0])[1]) == 1 for item in exporter_up):
            break
        time.sleep(5)
    else:
        raise RuntimeError("Docker container stats scrape target did not become UP")
    return {"status": "PASS", "platforms": platforms, "services": list(MONITOR_SERVICES),
            "application_scraping": application_result}


def reconcile_monitoring_network():
    expected_internal = monitoring_settings().get("MONITORING_NETWORK_INTERNAL", "false").lower() == "true"
    inspected = run(["docker", "network", "inspect", "streaming-monitoring-net"])
    network_recreated = False
    needs_recreate = inspected.returncode != 0
    if inspected.returncode == 0:
        rows = json.loads(inspected.stdout)
        if len(rows) != 1:
            raise RuntimeError("Expected exactly one existing monitoring bridge network")
        network = rows[0]
        members = network.get("Containers") or {}
        for container_id in members:
            record = json.loads(run(["docker", "inspect", container_id], check=True).stdout)[0]
            labels = record.get("Config", {}).get("Labels") or {}
            if labels.get("com.docker.compose.project") != PROJECT:
                raise RuntimeError("Monitoring network has a consumer outside the independent monitoring project")
        if bool(network.get("Internal")) != expected_internal:
            needs_recreate = True
            before_volumes = None
            before_apps = None
        else:
            before_volumes = None
            before_apps = None
    else:
        network = None
        members = {}
        before_volumes = None
        before_apps = None
    if not host_monitoring_ports_ready():
        needs_recreate = True
    if needs_recreate:
        if before_volumes is None:
            before_volumes = persistent_volume_snapshot()
            before_apps = app_snapshot()
        required_volumes = {
            "streaming-monitoring_streaming-monitoring-prometheus-data",
            "streaming-monitoring_streaming-monitoring-grafana-data",
        }
        if not required_volumes.issubset(before_volumes):
            raise RuntimeError("Prometheus or Grafana persistent volume is missing; monitoring resources were not recreated")
        if network is not None and bool(network.get("Internal")) != expected_internal:
            compose("stop", *MONITOR_SERVICES, timeout=240, check=True)
            for container_id in members:
                run(["docker", "network", "disconnect", "-f", "streaming-monitoring-net", container_id], check=True)
            run(["docker", "network", "rm", "streaming-monitoring-net"], check=True)
            network_recreated = True
        compose("up", "-d", "--no-deps", "--force-recreate", "--pull", "never",
                *MONITOR_SERVICES, timeout=600, check=True)
        result = deploy()
        if persistent_volume_snapshot() != before_volumes:
            raise RuntimeError("Monitoring named volumes changed during monitoring network reconciliation")
        if app_snapshot() != before_apps:
            raise RuntimeError("Application containers changed during monitoring network reconciliation")
        return {"status": "PASS", "network_recreated": network_recreated,
                "monitoring_containers_recreated": True, "internal": expected_internal,
                "persistent_volumes_preserved": True, "application_containers_preserved": True,
                "deployment": result}
    result = deploy()
    return {"status": "PASS", "network_recreated": False, "internal": expected_internal,
            "deployment": result}


def host_monitoring_ports_ready():
    for service, target_port in (("prometheus", "9090/tcp"), ("grafana", "3000/tcp")):
        ids = compose_container_ids(service)
        if len(ids) != 1:
            return False
        record = json.loads(run(["docker", "inspect", ids[0]], check=True).stdout)[0]
        bindings = (record.get("NetworkSettings", {}).get("Ports") or {}).get(target_port) or []
        expected_host_port = target_port.split("/", 1)[0]
        if not any(item.get("HostIp") == "127.0.0.1" and item.get("HostPort") == expected_host_port
                   for item in bindings):
            return False
    return True


def service_status():
    result = compose("ps", "--format", "json")
    if result.returncode:
        raise RuntimeError("Unable to inspect the monitoring Compose project")
    rows = []
    if result.stdout.strip():
        try:
            parsed = json.loads(result.stdout)
            items = parsed if isinstance(parsed, list) else [parsed]
        except json.JSONDecodeError:
            items = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
        for item in items:
            rows.append({"service": item.get("Service"), "state": item.get("State"), "health": item.get("Health", "")})
    return rows


def request_json(url, auth=None, timeout=10):
    headers = {"Accept": "application/json"}
    if auth:
        token = base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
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


def prom_query(query, password):
    url = PROM_URL + "/api/v1/query?" + urllib.parse.urlencode({"query": query})
    status, body = request_json(url, ("operator", password))
    return status, body.get("data", {}).get("result", [])


def prometheus_sample_rate(series):
    values = []
    for item in series:
        try:
            values.append(float(item["value"][1]))
        except (KeyError, IndexError, TypeError, ValueError):
            continue
    return sum(values) if values else None


def acceptance():
    statuses = service_status()
    if len(statuses) != len(MONITOR_SERVICES) or any(
            row["state"] != "running" or (row["service"] != "node-exporter" and row["health"] != "healthy")
            for row in statuses):
        raise RuntimeError("Monitoring services are not all running")
    passwords = ROOT / "secrets"
    prom_password = (passwords / "prometheus-operator-password").read_text().strip()
    grafana_password = (passwords / "grafana-admin-password").read_text().strip()
    evidence = {"checks": {}, "services": statuses, "host": "iMac18-2", "interfaces": {}, "container_metrics": {}}
    unauth_status, _ = request_json(PROM_URL + "/api/v1/targets")
    auth_status, targets = request_json(PROM_URL + "/api/v1/targets", ("operator", prom_password))
    evidence["checks"]["prometheus_auth"] = "PASS" if unauth_status == 401 and auth_status == 200 else "FAIL"
    active = targets.get("data", {}).get("activeTargets", [])
    jobs = {item.get("labels", {}).get("job"): item.get("health") for item in active}
    evidence["targets"] = jobs
    expected_jobs = ["host", "cadvisor", "docker-containers", "prometheus", "mediamtx"]
    if application_scraping_enabled():
        expected_jobs.extend(("stream-service", "camera-gateway", "video-ingest-agent"))
    evidence["checks"]["scrape_targets"] = "PASS" if all(jobs.get(job) == "up" for job in expected_jobs) else "FAIL"
    evidence["application_scraping"] = application_result if "application_result" in locals() else {
        "status": "ENABLED" if application_scraping_enabled() else "DISABLED"}
    tsdb_status, tsdb = request_json(PROM_URL + "/api/v1/status/tsdb", ("operator", prom_password))
    sample_code, sample_series = prom_query("rate(prometheus_tsdb_head_samples_appended_total[5m])", prom_password)
    samples_per_second = prometheus_sample_rate(sample_series)
    prom_id = compose("ps", "-q", "prometheus").stdout.strip()
    storage_result = run(["docker", "exec", prom_id, "du", "-sb", "/prometheus"]) if prom_id else None
    evidence["tsdb"] = {"http": tsdb_status,
                        "active_series": tsdb.get("data", {}).get("headStats", {}).get("numSeries"),
                        "samples_per_second": samples_per_second,
                        "samples_per_second_series": len(sample_series), "samples_http": sample_code,
                        "storage_bytes": int(storage_result.stdout.split()[0]) if storage_result and storage_result.returncode == 0 and storage_result.stdout.split() else None}
    evidence["checks"]["tsdb_self_scrape"] = "PASS" if (
        tsdb_status == 200 and evidence["tsdb"]["active_series"] is not None
        and sample_code == 200 and samples_per_second is not None
        and evidence["tsdb"]["storage_bytes"] is not None) else "FAIL"
    queries = {
        "cpu": "node_cpu_seconds_total{mode=\"idle\"}",
        "memory": "node_memory_MemAvailable_bytes",
        "swap": "node_memory_SwapTotal_bytes",
        "disk": "node_filesystem_size_bytes{mountpoint=\"/\"}",
        "network_rx": "node_network_receive_bytes_total{device=\"wlp2s0\"}",
        "network_tx": "node_network_transmit_bytes_total{device=\"wlp2s0\"}",
    }
    host_results = {}
    for name, query in queries.items():
        code, series = prom_query(query, prom_password)
        host_results[name] = {"http": code, "series": len(series)}
        if name.startswith("network_"):
            evidence["interfaces"][name] = [s.get("metric", {}).get("device") for s in series]
    evidence["host_metrics"] = host_results
    interfaces_ok = all("wlp2s0" in evidence["interfaces"].get(key, [])
                         for key in ("network_rx", "network_tx"))
    evidence["checks"]["host_metrics"] = "PASS" if (
        interfaces_ok and all(v["http"] == 200 and v["series"] for v in host_results.values())) else "FAIL"
    netdev = {}
    for line in Path("/proc/net/dev").read_text(encoding="utf-8").splitlines()[2:]:
        if ":" not in line:
            continue
        device, counters = line.split(":", 1)
        values = counters.split()
        if device.strip() == "wlp2s0" and len(values) >= 9:
            netdev = {"rx_bytes": int(values[0]), "tx_bytes": int(values[8])}
    network_comparison = {}
    for direction, name in (("rx_bytes", "network_rx"), ("tx_bytes", "network_tx")):
        _, samples = prom_query(queries[name], prom_password)
        value = float(samples[0].get("value", [0, 0])[1]) if samples else None
        host_value = netdev.get(direction)
        network_comparison[direction] = {"host_proc": host_value, "prometheus": value}
    evidence["host_network_counters"] = network_comparison
    evidence["checks"]["host_network_source"] = "PASS" if all(
        item["host_proc"] is not None and item["prometheus"] is not None
        and abs(item["host_proc"] - item["prometheus"]) <= max(1_000_000, item["host_proc"] * 0.02)
        for item in network_comparison.values()) else "FAIL"
    raw_metrics = (
        "streaming_container_cpu_usage_seconds_total", "streaming_container_memory_working_set_bytes",
        "streaming_container_network_receive_bytes_total", "streaming_container_network_transmit_bytes_total",
    )
    app_ids = [item["id"] for item in baseline_check()["containers"].values()]
    per_container_pass = True
    for metric in raw_metrics:
        code, series = prom_query(metric + '{id!="",id!="/"}', prom_password)
        ids = sorted({entry.get("metric", {}).get("id", "") for entry in series})
        matched = sum(any(cid in value for value in ids) for cid in app_ids)
        named_ids = {entry.get("metric", {}).get("id", "") for entry in series
                     if entry.get("metric", {}).get("name")}
        named = sum(any(cid in value for value in named_ids) for cid in app_ids)
        evidence["container_metrics"][metric] = {"http": code, "series": len(series),
                                                  "app_containers_identified": matched,
                                                  "series_with_container_name": named}
        per_container_pass = (per_container_pass and code == 200 and bool(series)
                              and matched == len(app_ids) and named == len(app_ids))
    evidence["checks"]["container_metrics_and_identity"] = "PASS" if per_container_pass else "FAIL"
    monitor_ids = run(["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={PROJECT}"])
    monitor_records = json.loads(run(["docker", "inspect", *monitor_ids.stdout.split()], check=True).stdout) if monitor_ids.stdout.split() else []
    proxy_records = [item for item in monitor_records
                     if (item.get("Config", {}).get("Labels") or {}).get("com.docker.compose.service") == "docker-api-proxy"]
    exporter_records = [item for item in monitor_records
                        if (item.get("Config", {}).get("Labels") or {}).get("com.docker.compose.service") == "docker-container-exporter"]
    filter_records = [item for item in monitor_records
                      if (item.get("Config", {}).get("Labels") or {}).get("com.docker.compose.service") == "docker-api-filter"]
    proxy = proxy_records[0] if len(proxy_records) == 1 else {}
    request_filter = filter_records[0] if len(filter_records) == 1 else {}
    exporter = exporter_records[0] if len(exporter_records) == 1 else {}
    proxy_env = set(proxy.get("Config", {}).get("Env") or [])
    filter_env = set(request_filter.get("Config", {}).get("Env") or [])
    exporter_env = set(exporter.get("Config", {}).get("Env") or [])
    socket_mounts = [mount for item in monitor_records for mount in item.get("Mounts", [])
                     if mount.get("Source") == "/var/run/docker.sock"]
    api_network = run(["docker", "network", "inspect", "streaming-monitoring-docker-api"])
    internal_api_network = False
    if api_network.returncode == 0:
        network_json = json.loads(api_network.stdout)
        internal_api_network = len(network_json) == 1 and network_json[0].get("Internal") is True
        connected_ids = network_container_ids(network_json[0]) if network_json else set()
        allowed_ids = {item.get("Id", "")[:12] for item in proxy_records + filter_records}
        internal_api_network = internal_api_network and connected_ids == allowed_ids
    filter_secure = (len(filter_records) == 1 and request_filter.get("HostConfig", {}).get("Privileged") is False
                     and request_filter.get("HostConfig", {}).get("ReadonlyRootfs") is True
                     and request_filter.get("Config", {}).get("User") == "65534:65534"
                     and "ALL" in (request_filter.get("HostConfig", {}).get("CapDrop") or []))
    collector_network = run(["docker", "network", "inspect", "streaming-monitoring-docker-collector"])
    collector_isolated = False
    if collector_network.returncode == 0:
        collector_json = json.loads(collector_network.stdout)
        collector_ids = network_container_ids(collector_json[0]) if collector_json else set()
        expected_collector_ids = {item.get("Id", "")[:12] for item in filter_records + exporter_records}
        collector_isolated = (len(collector_json) == 1 and collector_json[0].get("Internal") is True
                              and collector_ids == expected_collector_ids)
    no_api_host_publishing = all(not any(bindings for bindings in
                                         (item.get("NetworkSettings", {}).get("Ports") or {}).values())
                                 for item in proxy_records + filter_records)
    exact_projects = "DOCKER_ALLOWED_PROJECTS=phase426b-imac18-2,streaming-monitoring" in filter_env
    narrow_upstream = "DOCKER_API_UPSTREAM=http://docker-api-proxy:2375" in filter_env
    collector_uses_filter = "DOCKER_API_URL=http://docker-api-filter:2376/v1.44" in exporter_env
    exporter_projects = "DOCKER_ALLOWED_PROJECTS=phase426b-imac18-2,streaming-monitoring" in exporter_env
    secure_proxy = (len(proxy_records) == 1 and proxy.get("HostConfig", {}).get("Privileged") is False
                    and "POST=0" in proxy_env and "CONTAINERS=1" in proxy_env
                    and all(f"{key}=0" in proxy_env for key in ("AUTH", "SECRETS", "EVENTS", "EXEC", "IMAGES", "NETWORKS", "VOLUMES", "SERVICES", "SWARM", "INFO"))
                    and len(socket_mounts) == 1 and socket_mounts[0].get("RW") is False
                    and "ALL" in (proxy.get("HostConfig", {}).get("CapDrop") or [])
                    and proxy.get("HostConfig", {}).get("ReadonlyRootfs") is True
                    and "no-new-privileges:true" in (proxy.get("HostConfig", {}).get("SecurityOpt") or [])
                    and internal_api_network and collector_isolated and filter_secure
                    and no_api_host_publishing and exact_projects and exporter_projects
                    and narrow_upstream and collector_uses_filter and len(exporter_records) == 1)
    evidence["checks"]["docker_api_read_only_scope"] = "PASS" if secure_proxy else "FAIL"
    evidence["docker_api_access"] = {"socket_mount_count": len(socket_mounts), "post_disabled": "POST=0" in proxy_env,
                                     "container_api_enabled": "CONTAINERS=1" in proxy_env,
                                     "internal_network": internal_api_network,
                                     "request_filter_network": collector_isolated,
                                     "request_filter_project_scope": exact_projects,
                                     "exporter_uses_filtered_api": collector_uses_filter,
                                     "container_metadata_filtered": filter_secure,
                                     "api_services_unpublished": no_api_host_publishing,
                                     "allowed_routes": ["GET /v1.44/containers/json?all=0",
                                                         "GET /v1.44/containers/{allowlisted-id}/stats?stream=false"],
                                     "exposed_metadata": ["container ID", "name", "Compose project", "Compose service"],
                                     "privileged": proxy.get("HostConfig", {}).get("Privileged")}
    evidence["cadvisor_compatibility"] = {
        "status": "BLOCKED",
        "reason": "Docker Engine 29.10.1 uses the containerd snapshotter with overlayfs; cAdvisor v0.61.1 Docker factory requires /run/containerd/containerd.sock for rootfs discovery. That socket was not mounted. Container network and Docker-name metrics are supplied by the separate read-only Docker API stats exporter.",
    }
    grafana_health, health = request_json(GRAFANA_URL + "/api/health", ("admin", grafana_password))
    datasource_status, datasource = request_json(GRAFANA_URL + "/api/datasources/uid/prometheus/health", ("admin", grafana_password))
    home_status, home = request_json(GRAFANA_URL + "/api/dashboards/home", ("admin", grafana_password))
    dash = {}
    dashboard_bodies = {}
    for uid in ("streaming-platform-overview", "streaming-infra", "streaming-containers",
                "streaming-camera-telemetry"):
        code, body = request_json(GRAFANA_URL + "/api/dashboards/uid/" + uid, ("admin", grafana_password))
        dash[uid] = code == 200 and body.get("dashboard", {}).get("uid") == uid
        if code == 200:
            dashboard_bodies[uid] = body.get("dashboard", {})
    def dashboard_expressions(node):
        expressions = []
        if isinstance(node, dict):
            for key, value in node.items():
                if key in {"expr", "query"} and isinstance(value, str):
                    expressions.append(value)
                expressions.extend(dashboard_expressions(value))
        elif isinstance(node, list):
            for value in node:
                expressions.extend(dashboard_expressions(value))
        return expressions
    container_expressions = dashboard_expressions(dashboard_bodies.get("streaming-containers", {}))
    required_container_metrics = ("streaming_container_cpu_usage_seconds_total",
                                  "streaming_container_memory_working_set_bytes",
                                  "streaming_container_network_receive_bytes_total",
                                  "streaming_container_network_transmit_bytes_total")
    container_dashboard = all(any(metric in expression for expression in container_expressions)
                              for metric in required_container_metrics)
    evidence["grafana"] = {"health_http": grafana_health, "health_database": health.get("database"),
                           "datasource_http": datasource_status, "datasource_status": datasource.get("status"),
                           "home_http": home_status, "home_uid": home.get("dashboard", {}).get("uid"),
                           "dashboards": dash, "container_dashboard_metric_queries": container_dashboard}
    evidence["checks"]["grafana_provisioning"] = "PASS" if (
        grafana_health == 200 and health.get("database") == "ok" and datasource_status == 200
        and datasource.get("status") == "OK" and home_status == 200
        and home.get("dashboard", {}).get("uid") == "streaming-platform-overview" and all(dash.values())
        and container_dashboard) else "FAIL"
    grafana_rows = compose("ps", "-q", "grafana")
    grafana_id = grafana_rows.stdout.strip()
    runtime_uid = run(["docker", "exec", grafana_id, "id", "-u"]) if grafana_id else None
    evidence["grafana"]["runtime_uid"] = runtime_uid.stdout.strip() if runtime_uid and runtime_uid.returncode == 0 else None
    evidence["checks"]["grafana_uid_472"] = "PASS" if evidence["grafana"]["runtime_uid"] == "472" else "FAIL"
    current_app = baseline_check()
    original_app = json.loads(BASELINE.read_text(encoding="utf-8"))
    evidence["application_preservation"] = {
        "status": "PASS",
        "streaming_container_ids_restarts_health": "unchanged",
        "mediamtx_before": original_app["mediamtx"],
        "mediamtx_after": current_app["mediamtx"],
        "rtsp_session_delta": ((current_app["mediamtx"].get("rtsp_sessions") or 0)
                                - (original_app["mediamtx"].get("rtsp_sessions") or 0)),
    }
    ids = run(["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={PROJECT}"])
    port_safe = False
    if ids.returncode == 0 and ids.stdout.split():
        inspected = json.loads(run(["docker", "inspect", *ids.stdout.split()], check=True).stdout)
        port_safe = all(
            binding.get("HostIp") in {"127.0.0.1", "::1"}
            for item in inspected for bindings in (item.get("NetworkSettings", {}).get("Ports") or {}).values()
            for binding in (bindings or []))
    evidence["checks"]["private_ports"] = "PASS" if port_safe else "FAIL"
    evidence["checks"]["application_preservation"] = "PASS"
    evidence["overall"] = "PASS" if all(value == "PASS" for value in evidence["checks"].values()) else "FAIL"
    write_json(EVIDENCE, evidence)
    return evidence


def summarize_resource_samples(samples):
    def number(value):
        match = re.fullmatch(r"\s*([0-9.]+)\s*([kmgt]?i?B)?\s*", value, re.IGNORECASE)
        if not match:
            return None
        unit = (match.group(2) or "B").lower()
        factor = {"b": 1, "kb": 1000, "mb": 1000**2, "gb": 1000**3, "tb": 1000**4,
                  "kib": 1024, "mib": 1024**2, "gib": 1024**3, "tib": 1024**4}.get(unit)
        return float(match.group(1)) * factor if factor else None

    def pair(value):
        try:
            left, right = value.split("/", 1)
            return number(left), number(right)
        except ValueError:
            return None, None

    summary = {}
    for service in MONITOR_SERVICES:
        service_samples = [row for sample in samples for row in sample["services"] if row["service"] == service]
        if not service_samples:
            raise RuntimeError(f"Resource samples contain no observations for {service}")
        cpu_values = [float(row["cpu_percent"].rstrip("%")) for row in service_samples]
        memory_values = [pair(row["memory"])[0] for row in service_samples]
        pid_values = [int(row["pids"]) for row in service_samples]
        if any(value is None for value in memory_values):
            raise RuntimeError(f"Resource samples contain an invalid memory value for {service}")
        counters = {}
        for field in ("network_io", "block_io"):
            parsed = [pair(row[field]) for row in service_samples]
            for index, direction in enumerate(("read_or_rx", "write_or_tx")):
                values = [item[index] for item in parsed if item[index] is not None]
                deltas = [values[i] - values[i - 1] for i in range(1, len(values))]
                counters[f"{field}_{direction}_delta_bytes"] = values[-1] - values[0] if len(values) > 1 else 0
                counters[f"{field}_{direction}_max_interval_delta_bytes"] = max(deltas, default=0)
        summary[service] = {"samples": len(service_samples),
                            "cpu_percent_average": sum(cpu_values) / len(cpu_values),
                            "cpu_percent_maximum": max(cpu_values),
                            "memory_bytes_average": sum(memory_values) / len(memory_values),
                            "memory_bytes_maximum": max(memory_values),
                            "pids_average": sum(pid_values) / len(pid_values),
                            "pids_maximum": max(pid_values), **counters}
    aggregate_cpu, aggregate_memory = [], []
    for sample in samples:
        cpu_total, memory_total = 0.0, 0.0
        for row in sample["services"]:
            cpu_total += float(row["cpu_percent"].rstrip("%"))
            memory_total += pair(row["memory"])[0] or 0
        aggregate_cpu.append(cpu_total)
        aggregate_memory.append(memory_total)
    aggregate = {
        "cpu_percent_average": sum(aggregate_cpu) / len(aggregate_cpu),
        "cpu_percent_maximum": max(aggregate_cpu),
        "memory_bytes_average": sum(aggregate_memory) / len(aggregate_memory),
        "memory_bytes_maximum": max(aggregate_memory),
    }
    return summary, aggregate


def measure(duration=600, interval=15):
    if duration < 600 or interval <= 0:
        raise RuntimeError("Resource measurement requires at least 600 seconds and a positive interval")
    # Functional gates must pass before the resource window begins.
    functional = acceptance()
    if functional["overall"] != "PASS":
        raise RuntimeError("Functional acceptance did not pass; resource window was not started")
    samples = []
    ids_result = compose("ps", "-q", *MONITOR_SERVICES)
    if ids_result.returncode or len(ids_result.stdout.split()) != len(MONITOR_SERVICES):
        raise RuntimeError("Unable to enumerate monitoring containers for resource sampling")
    start = time.monotonic()
    deadline = start + duration
    while True:
        result = run(["docker", "stats", "--no-stream", "--format", "{{json .}}", *ids_result.stdout.split()])
        if result.returncode:
            raise RuntimeError("Unable to collect monitoring container statistics")
        rows = []
        for line in result.stdout.splitlines():
            item = json.loads(line)
            service = next((name for name in MONITOR_SERVICES if item.get("Name", "").endswith("-" + name + "-1")), None)
            if service:
                rows.append({"service": service, "cpu_percent": item.get("CPUPerc"),
                             "memory": item.get("MemUsage"), "network_io": item.get("NetIO"),
                             "block_io": item.get("BlockIO"), "pids": item.get("PIDs")})
        if {row["service"] for row in rows} != set(MONITOR_SERVICES):
            raise RuntimeError("A monitoring service was missing from a resource sample")
        samples.append({"elapsed_seconds": round(time.monotonic() - start, 1), "services": rows})
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(interval, remaining))
    output = {"duration_seconds": samples[-1]["elapsed_seconds"], "sample_count": len(samples), "samples": samples}
    write_json(ROOT / "state/resource-measurement.json", output)
    baseline_check()
    output["per_service_observations"], output["aggregate"] = summarize_resource_samples(samples)
    write_json(ROOT / "state/resource-measurement.json", output)
    final_acceptance = acceptance()
    return {"status": "PASS" if final_acceptance["overall"] == "PASS" else "FAIL",
            "duration_seconds": output["duration_seconds"], "samples": len(samples),
            "aggregate": output["aggregate"],
            "per_service_observations": {name: {"samples": data["samples"]}
                                          for name, data in output["per_service_observations"].items()}}


def application_rollback():
    rollback_application_targets()
    ids = compose_container_ids("prometheus")
    if len(ids) == 1:
        # Atomic host-file replacement does not update a single-file bind mount.
        # Recreate only Prometheus so it reads the restored configuration while
        # Compose retains its project-scoped TSDB volume.
        compose("up", "-d", "--no-deps", "--force-recreate", "--pull", "never", "prometheus",
                timeout=180, check=True)
        ids = compose_container_ids("prometheus")
        if len(ids) != 1:
            raise RuntimeError("Prometheus container was not recreated for rollback")
        check = run(["docker", "exec", ids[0], "promtool", "check", "config", "/etc/prometheus/prometheus.yml"])
        if check.returncode:
            raise RuntimeError("Prometheus rejected the restored baseline configuration")
    return {"status": "PASS", "scrape_config": "baseline", "application_network": "detached"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preflight", "deploy", "upgrade", "status", "acceptance", "measure", "summarize", "security-rollout", "camera-telemetry-baseline", "camera-telemetry-acceptance", "application-attach", "application-rollback", "refresh-baseline", "reconcile-network", "stop", "rollback"))
    args = parser.parse_args()
    try:
        if args.action == "preflight":
            result = preflight()
        elif args.action in {"deploy", "upgrade"}:
            result = deploy()
        elif args.action == "reconcile-network":
            result = reconcile_monitoring_network()
        elif args.action == "status":
            result = {"services": service_status(), "application_preservation": baseline_check()}
        elif args.action == "acceptance":
            result = acceptance()
        elif args.action == "security-rollout":
            result = security_rollout()
        elif args.action == "camera-telemetry-baseline":
            result = camera_telemetry_baseline()
        elif args.action == "camera-telemetry-acceptance":
            result = camera_telemetry_acceptance()
        elif args.action == "application-attach":
            result = connect_application_targets()
        elif args.action == "application-rollback":
            result = application_rollback()
        elif args.action == "refresh-baseline":
            result = refresh_application_baseline()
        elif args.action == "measure":
            result = measure()
        elif args.action == "summarize":
            measurement_path = ROOT / "state/resource-measurement.json"
            measurement = json.loads(measurement_path.read_text(encoding="utf-8"))
            measurement["per_service_observations"], measurement["aggregate"] = summarize_resource_samples(measurement["samples"])
            write_json(measurement_path, measurement)
            final_acceptance = acceptance()
            result = {"status": "PASS" if measurement["duration_seconds"] >= 600
                      and measurement["sample_count"] >= 2 and final_acceptance["overall"] == "PASS" else "FAIL",
                      "duration_seconds": measurement["duration_seconds"], "samples": measurement["sample_count"],
                      "aggregate": measurement["aggregate"],
                      "per_service_observations": measurement["per_service_observations"]}
        elif args.action in {"stop", "rollback"}:
            baseline_check()
            run(["docker", "compose", "--project-name", PROJECT, "--env-file", str(ROOT / "monitoring.env"),
                 "--file", str(ROOT / "docker-compose.imac-monitoring.yml"), "stop", *MONITOR_SERVICES], check=True)
            baseline_check()
            result = {"status": "PASS", "stopped": list(MONITOR_SERVICES), "volumes_preserved": True}
        print(json.dumps(result, sort_keys=True))
        return 0 if result.get("status", result.get("overall", "PASS")) == "PASS" else 1
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError) as error:
        print(json.dumps({"status": "BLOCKED", "reason": str(error)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
