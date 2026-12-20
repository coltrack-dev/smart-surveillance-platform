#!/usr/bin/env python3
"""Run combined Stream Service and Video Ingest Agent monitoring acceptance on VMware."""

import argparse
import base64
import importlib.util
import json
import os
import pwd
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STREAM_IMAGE = os.environ.get("PHASE44C4A2_STREAM_SERVICE_IMAGE", "phase44c2c/stream-service:release-895b538-c2c")
AGENT_IMAGE = os.environ.get("PHASE44C4A2_AGENT_IMAGE", "surveillance/video-ingest-agent:phase44c3-20261218")
PROM_IMAGE = "prom/prometheus@sha256:1f0f50f06acaceb0f5670d2c8a658a599affe7b0d8e78b898c1035653849a702"
GRAFANA_IMAGE = "grafana/grafana:11.5.2@sha256:8b37a2f028f164ce7b9889e1765b9d6ee23fec80f871d156fbf436d6198d32b7"
MEDIAMTX_IMAGE = "bluenviron/mediamtx:1.13.1"
SUPPORT_IMAGES = ("postgres:16.13-alpine", "redis:8.12.0-alpine3.23", "nginx:1.28.0-alpine",
                  "python:3.12-alpine", "surveillance/camera-gateway:streaming")
RUNNER_NAME = "phase44c4a2-vmware-combined-acceptance"
OPERATIONAL_PROJECTS = {"phase426b-imac18-2", "phase426b-vmware-gateway", "phase43-public-gateway"}


def run(args, *, cwd=ROOT, timeout=120, check=True, env=None):
    result = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env)
    if check and result.returncode:
        tail = (result.stderr or result.stdout).strip().splitlines()[-8:]
        raise RuntimeError(f"{Path(args[0]).name} failed ({result.returncode}): {' | '.join(tail)}")
    return result


def available_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def load_full_chain_module():
    spec = importlib.util.spec_from_file_location("phase44c2c_full_chain", ROOT / "scripts/phase44c2c-full-chain-acceptance.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def docker_json(args):
    return json.loads(run(["docker", *args]).stdout)


def existing_subnets():
    found = set()
    listed = run(["docker", "network", "ls", "-q"])
    for item in listed.stdout.splitlines():
        try:
            records = docker_json(["network", "inspect", item])
            for cfg in records[0].get("IPAM", {}).get("Config", []):
                if cfg.get("Subnet"):
                    found.add(cfg["Subnet"])
        except Exception:
            continue
    return found


def choose_subnets():
    used = existing_subnets()
    candidates = [(f"10.253.{n}.0/24", f"10.254.{n}.0/24", f"10.252.{n}.0/24") for n in range(80, 250)]
    secrets.SystemRandom().shuffle(candidates)
    for monitor, app, observe in candidates:
        if len({monitor, app, observe}) == 3 and not ({monitor, app, observe} & used):
            return monitor, app, observe
    raise RuntimeError("No free private /24 subnet pair is available for isolated acceptance")


def compose(project, env_path, compose_path, *args, check=True, timeout=180):
    return run(["docker", "compose", "--project-name", project, "--env-file", str(env_path),
                "--file", str(compose_path), *args], timeout=timeout, check=check)


def http_json(url, *, method="GET", body=None, token=None, basic=None, timeout=8):
    headers = {"Accept": "application/json"}
    data = None if body is None else json.dumps(body).encode()
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    if basic:
        headers["Authorization"] = "Basic " + base64.b64encode((basic[0] + ":" + basic[1]).encode()).decode()
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, b""


def monitor_http_json(service, url, *, body=None, basic=None, timeout=20):
    # Monitoring networks are deliberately internal. Query the APIs from their
    # own containers instead of publishing Prometheus or Grafana on the host.
    command = ["docker", "exec", f"{monitor_project}-{service}-1", "wget", "-qO-", "--timeout", str(timeout), "--tries", "1"]
    if basic:
        authorization = base64.b64encode(f"{basic[0]}:{basic[1]}".encode()).decode()
        command.extend(("--header", "Authorization: Basic " + authorization))
    if body is not None:
        command.extend(("--header", "Content-Type: application/json", "--post-data", json.dumps(body, separators=(",", ":"))))
    command.append(url)
    response = run(command, timeout=timeout + 5, check=False)
    return (200 if response.returncode == 0 else 0), response.stdout.encode()


def wait_until(predicate, description, timeout=180):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except Exception:
            pass
        time.sleep(1)
    raise RuntimeError(description + " timed out")


def prom_query(url, expression):
    status, payload = monitor_http_json("prometheus", url + "/api/v1/query?" + urllib.parse.urlencode({"query": expression}))
    parsed = json.loads(payload) if payload else {}
    if status != 200 or parsed.get("status") != "success":
        raise RuntimeError("Prometheus query failed")
    return parsed["data"]["result"]


def target_health(url, job):
    status, payload = monitor_http_json("prometheus", url + "/api/v1/targets?state=active")
    rows = json.loads(payload).get("data", {}).get("activeTargets", []) if status == 200 else []
    return [row for row in rows if row.get("labels", {}).get("job") == job]


def wait_for_target(url, job, description, timeout=300):
    try:
        wait_until(lambda: len(target_health(url, job)) == 1 and target_health(url, job)[0].get("health") == "up",
                   description, timeout)
    except RuntimeError as error:
        rows = target_health(url, job)
        health = rows[0].get("health", "unknown") if rows else "missing"
        detail = rows[0].get("lastError", "")[:240] if rows else ""
        raise RuntimeError(f"{description} timed out (health={health}; lastError={detail or 'none'})") from error


def grafana_query(url, password, expression):
    body = {"from": "now-15m", "to": "now", "queries": [{"refId": "A", "datasource": {"type": "prometheus", "uid": "prometheus"},
            "expr": expression, "editorMode": "code", "range": True, "instant": False, "intervalMs": 2000, "maxDataPoints": 500}]}
    status, payload = monitor_http_json("grafana", url + "/api/ds/query", body=body, basic=("admin", password), timeout=20)
    if status != 200:
        raise RuntimeError("Grafana datasource query failed")
    parsed = json.loads(payload)
    frames = parsed.get("results", {}).get("A", {}).get("frames", [])
    return bool(frames), len(frames)


def sanitized_diagnostics(output_dir, projects, secrets_to_redact):
    report = {"projects": projects, "containers": {}}
    for project in projects:
        listed = run(["docker", "ps", "-aq", "--filter", f"label=com.docker.compose.project={project}"], check=False)
        for container in listed.stdout.split():
            inspect = run(["docker", "inspect", container], check=False)
            if inspect.returncode:
                continue
            obj = json.loads(inspect.stdout)[0]
            name = obj.get("Name", "").lstrip("/")
            logs = run(["docker", "logs", "--tail", "100", container], check=False)
            lines = (logs.stdout + "\n" + logs.stderr).splitlines()
            safe_lines = []
            for line in lines[-100:]:
                for secret in secrets_to_redact:
                    if secret:
                        line = line.replace(secret, "[REDACTED]")
                safe_lines.append(line[:1500])
            report["containers"][name] = {"state": obj.get("State", {}).get("Status"),
                "health": obj.get("State", {}).get("Health", {}).get("Status"), "logs": safe_lines}
    path = output_dir / "failure-diagnostics.json"
    path.write_text(json.dumps(report, indent=2) + "\n")
    path.chmod(0o600)
    return str(path)


def main():
    global monitor_project
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep-on-failure", action="store_true", default=True)
    parser.add_argument("--no-cleanup-on-success", action="store_true")
    parser.add_argument("--stream-project-prefix", default="phase44c4a2-vmware-stream")
    parser.add_argument("--monitoring-project-prefix", default="phase44c4a2-vmware-monitor")
    parser.add_argument("--application-network-prefix", default="phase44c4a2-vmware-app-observe")
    parser.add_argument("--monitoring-network-prefix", default="phase44c4a2-vmware-monitor-net")
    parser.add_argument("--stream-target", default="stream-a:8094", help="Compose service alias and metrics port")
    parser.add_argument("--agent-target", default="video-ingest-agent:8098", help="Compose service alias and metrics port")
    parser.add_argument("--expected-container", action="append", dest="expected_containers",
                        help="Exact running Compose service inventory; repeat for each expected service")
    args = parser.parse_args()
    run_id = uuid.uuid4().hex[:10]
    app_project = f"{args.stream_project_prefix}-{run_id}"
    monitor_project = f"{args.monitoring_project_prefix}-{run_id}"
    stream_alias, stream_port_text = args.stream_target.rsplit(":", 1)
    agent_alias, agent_port_text = args.agent_target.rsplit(":", 1)
    stream_port, agent_metrics_port = int(stream_port_text), int(agent_port_text)
    if not (1 <= stream_port <= 65535 and 1 <= agent_metrics_port <= 65535):
        raise RuntimeError("Metric target ports must be valid TCP ports")
    if not all(name and all(ch.isalnum() or ch in "-_." for ch in name)
               for name in (app_project, monitor_project, args.application_network_prefix, args.monitoring_network_prefix)):
        raise RuntimeError("Project and network prefixes may contain only letters, numbers, dot, underscore and hyphen")
    forbidden_prefixes = ("phase426b-", "phase43-", "phase37f-", "phase34-")
    if (app_project in OPERATIONAL_PROJECTS or monitor_project in OPERATIONAL_PROJECTS
            or any(app_project.startswith(prefix) or monitor_project.startswith(prefix) for prefix in forbidden_prefixes)):
        raise RuntimeError("Refusing operational project name")
    image_ids = {}
    for image in (STREAM_IMAGE, AGENT_IMAGE, PROM_IMAGE, GRAFANA_IMAGE, MEDIAMTX_IMAGE, *SUPPORT_IMAGES):
        checked = run(["docker", "image", "inspect", image, "--format", "{{.Id}}"], check=False)
        if checked.returncode:
            raise RuntimeError("Required existing acceptance image is unavailable locally; runner never builds or pulls images")
        image_ids[image] = checked.stdout.strip()

    monitor_subnet, app_subnet, observe_subnet = choose_subnets()
    app = load_full_chain_module()
    app.PROJECT = app_project
    app.DIR = Path("/tmp") / f"{RUNNER_NAME}-{run_id}"
    app.SUBNET = app_subnet
    app.GATEWAY = app_subnet.replace("0/24", "1")
    app.IMAGE = STREAM_IMAGE
    state = app.setup_files()
    app.EDGE_BODY_SAMPLES = []
    state["synthetic_agent_token"] = secrets.token_urlsafe(40)
    state["agent_reader_password"] = "synthetic-only"
    (app.DIR / "state.json").write_text(json.dumps(state))
    (app.DIR / "state.json").chmod(0o600)

    # The application project owns only synthetic Streaming dependencies and services.
    compose_text = (app.DIR / "compose.yml").read_text()
    compose_text = compose_text.replace("  prometheus:\n", "  prometheus:\n    profiles: [standalone-monitoring-disabled]\n", 1)
    compose_text = compose_text.replace("  grafana:\n", "  grafana:\n    profiles: [standalone-monitoring-disabled]\n", 1)
    agent_services = f'''  mediamtx:
    image: {MEDIAMTX_IMAGE}
    expose: ["8554"]
    networks: [acceptance]
  source-a:
    image: {AGENT_IMAGE}
    entrypoint: ["ffmpeg"]
    command: [-hide_banner, -loglevel, error, -re, -f, lavfi, -i, "testsrc=size=640x360:rate=15", -c:v, libx264, -pix_fmt, yuv420p, -preset, ultrafast, -tune, zerolatency, -g, "30", -f, rtsp, -rtsp_transport, tcp, rtsp://mediamtx:8554/source-a]
    depends_on: [mediamtx]
    restart: unless-stopped
    networks: [acceptance]
  video-ingest-agent:
    image: {AGENT_IMAGE}
    environment:
      AGENT_ID: phase44c4a2-synthetic
      AGENT_BIND: 0.0.0.0:8098
      AGENT_AUTH_MODE: required
      AGENT_API_TOKEN: {state['synthetic_agent_token']}
      AGENT_OUTPUT_PROBE_HOST: mediamtx:8554
      AGENT_OUTPUT_PROBE_USERNAME: acceptance-reader
      AGENT_OUTPUT_PROBE_PASSWORD: synthetic-only
      AGENT_READY_TIMEOUT_SECONDS: "10"
      AGENT_OUTPUT_READY_TIMEOUT_SECONDS: "20"
      AGENT_OUTPUT_HEALTH_INTERVAL_SECONDS: "3"
      AGENT_OUTPUT_STALL_TIMEOUT_SECONDS: "30"
      AGENT_PROCESS_METRICS_INTERVAL_SECONDS: "2"
      AGENT_MAX_PIPELINES: "4"
      AGENT_MAX_CONCURRENT_PROBES: "2"
    depends_on: [mediamtx]
    ports:
      - target: 8098
        published: "0"
        host_ip: 127.0.0.1
    networks: [acceptance]
'''
    compose_text = compose_text.replace("  prometheus:\n", agent_services + "  prometheus:\n", 1)
    (app.DIR / "compose.yml").write_text(compose_text)
    (app.DIR / "compose.yml").chmod(0o600)

    monitor_dir = app.DIR / "monitoring"
    monitor_dir.mkdir(mode=0o700)
    monitoring_root = monitor_dir / "ansible-installed"
    runtime_owner = pwd.getpwuid(os.getuid()).pw_name
    runtime_owner_uid = os.getuid()
    runtime_secret_group = os.getgid()
    ansible_tmp = monitor_dir / "ansible-tmp"
    ansible_tmp.mkdir(mode=0o700)
    ansible_env = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(ansible_tmp))
    oidc_secret = state["prom_client_secret"]
    agent_token = state["synthetic_agent_token"]
    prom_port, grafana_port = available_port(), available_port()
    app_net = f"{args.application_network_prefix}-{run_id}"
    mon_net = f"{args.monitoring_network_prefix}-{run_id}"
    cfg = f'''global:
  scrape_interval: 2s
  scrape_timeout: 1s
  evaluation_interval: 2s
scrape_configs:
  - job_name: stream-service
    metrics_path: /actuator/prometheus
    scrape_interval: 2s
    oauth2:
      client_id: phase44c2b-prometheus
      client_secret_file: /run/secrets/streaming-monitoring-oidc-client-secret
      token_url: http://hls-origin:8080/token
    static_configs:
      - targets: [{stream_alias}:{stream_port}]
  - job_name: video-ingest-agent
    metrics_path: /metrics
    scrape_interval: 2s
    authorization:
      type: Bearer
      credentials_file: /run/secrets/streaming-agent-metrics-token
    static_configs:
      - targets: [{agent_alias}:{agent_metrics_port}]
'''
    (monitor_dir / "prometheus-applications.yml").write_text(cfg)
    (monitor_dir / "prometheus-baseline.yml").write_text("global:\n  scrape_interval: 2s\nscrape_configs:\n  - job_name: prometheus\n    static_configs:\n      - targets: [prometheus:9090]\n")
    (monitor_dir / "agent-token").write_text(agent_token + "\n")
    for filename in ("prometheus-applications.yml", "prometheus-baseline.yml", "agent-token"):
        (monitor_dir / filename).chmod(0o600)
    ds_file = monitor_dir / "datasource.yml"
    ds_file.write_text("apiVersion: 1\ndatasources:\n  - name: Prometheus\n    uid: prometheus\n    type: prometheus\n    access: proxy\n    url: http://prometheus:9090\n    isDefault: true\n")
    ds_file.chmod(0o644)
    runtime_compose = monitor_dir / "compose.yml"
    runtime_compose.write_text(f'''services:
  prometheus:
    image: {PROM_IMAGE}
    group_add: ["${{MONITORING_SECRET_GROUP}}"]
    command: [--config.file=/etc/prometheus/prometheus.yml, --storage.tsdb.path=/prometheus, --storage.tsdb.retention.time=2h, --web.listen-address=0.0.0.0:9090]
    read_only: true
    cap_drop: [ALL]
    security_opt: [no-new-privileges:true]
    tmpfs: ["/tmp:rw,noexec,nosuid,size=16m", "/prometheus:rw,noexec,nosuid,size=128m,uid=65534,gid=65534"]
    volumes:
      - {monitoring_root}/prometheus.yml:/etc/prometheus/prometheus.yml:ro
      - {monitoring_root}/secrets/streaming-agent-metrics-token:/run/secrets/streaming-agent-metrics-token:ro
      - {monitoring_root}/secrets/streaming-monitoring-oidc-client-secret:/run/secrets/streaming-monitoring-oidc-client-secret:ro
    networks: [monitoring, application-observe]
    healthcheck:
      test: [CMD, wget, --quiet, --spider, http://localhost:9090/-/healthy]
      interval: 3s
      timeout: 3s
      retries: 30
  grafana:
    image: {GRAFANA_IMAGE}
    user: "472:472"
    group_add: ["${{MONITORING_SECRET_GROUP}}"]
    read_only: true
    cap_drop: [ALL]
    security_opt: [no-new-privileges:true]
    tmpfs: ["/tmp:rw,noexec,nosuid,size=16m", "/var/lib/grafana:rw,noexec,nosuid,size=64m"]
    environment:
      GF_SECURITY_ADMIN_USER: admin
      GF_SECURITY_ADMIN_PASSWORD__FILE: /run/secrets/grafana-admin-password
      GF_AUTH_ANONYMOUS_ENABLED: "false"
      GF_USERS_ALLOW_SIGN_UP: "false"
      GF_PATHS_PROVISIONING: /etc/grafana/provisioning
      GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH: /var/lib/grafana/dashboards/overview/platform-overview.json
      GF_PLUGINS_PREINSTALL_DISABLED: "true"
      GF_PLUGINS_PLUGIN_ADMIN_ENABLED: "false"
      GF_ANALYTICS_REPORTING_ENABLED: "false"
      GF_ANALYTICS_CHECK_FOR_UPDATES: "false"
      GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES: "false"
    volumes:
      - {ROOT}/deploy/monitoring/grafana/provisioning/dashboards:/etc/grafana/provisioning/dashboards:ro
      - {ROOT}/deploy/monitoring/grafana/dashboards:/var/lib/grafana/dashboards:ro
      - {ds_file}:/etc/grafana/provisioning/datasources/prometheus.yml:ro
      - {monitoring_root}/secrets/grafana-admin-password:/run/secrets/grafana-admin-password:ro
    networks: [monitoring]
    healthcheck:
      test: [CMD, wget, --quiet, --spider, http://localhost:3000/api/health]
      interval: 3s
      timeout: 3s
      retries: 45
networks:
  monitoring:
    name: {mon_net}
    internal: true
    ipam:
      config:
        - subnet: ${{MONITORING_SUBNET}}
  application-observe:
    name: {app_net}
    internal: true
    ipam:
      config:
        - subnet: ${{MONITORING_APPLICATION_SUBNET}}
''')
    runtime_compose.chmod(0o600)
    (monitor_dir / "oidc-secret").write_text(oidc_secret + "\n")
    (monitor_dir / "oidc-secret").chmod(0o600)
    monitor_env = monitor_dir / "monitor.env"
    monitor_env.write_text(f"MONITORING_PROMETHEUS_PORT={prom_port}\nMONITORING_GRAFANA_PORT={grafana_port}\nMONITORING_SUBNET={monitor_subnet}\nMONITORING_APPLICATION_SUBNET={observe_subnet}\nMONITORING_SECRET_GROUP={runtime_secret_group}\nGRAFANA_TEST_PASSWORD={state['grafana_password']}\n")
    monitor_env.chmod(0o600)

    # App project gets its unique name and network. Its legacy Prometheus/Grafana services are disabled by profile.
    default_inventory = ["postgres", "redis", "hls-origin", "stream-a", "stream-b", "camera-gateway", "edge-collector", "nginx-edge", "mediamtx", "source-a", "video-ingest-agent"]
    target_inventory = args.expected_containers or default_inventory
    if len(set(target_inventory)) != len(target_inventory) or not {"stream-a", "video-ingest-agent", "mediamtx", "hls-origin"}.issubset(target_inventory):
        raise RuntimeError("Expected container inventory must uniquely include the Stream Service, Agent, MediaMTX and synthetic OIDC fixture")
    target_map = {"stream-a": stream_alias, "video-ingest-agent": agent_alias,
                  "mediamtx": "mediamtx", "hls-origin": "hls-origin"}
    vars_file = monitor_dir / "ansible-vars.json"
    vars_data = {
        "monitoring_action": "runtime-deploy", "monitoring_application_project": app_project,
        "monitoring_runtime_root": str(monitoring_root), "monitoring_runtime_project": monitor_project,
        "monitoring_runtime_compose_source": str(runtime_compose),
        "monitoring_runtime_application_config_source": str(monitor_dir / "prometheus-applications.yml"),
        "monitoring_runtime_baseline_config_source": str(monitor_dir / "prometheus-baseline.yml"),
        "monitoring_runtime_application_targets": target_map, "monitoring_runtime_expected_containers": target_inventory,
        "monitoring_runtime_application_network": app_net, "monitoring_runtime_application_subnet": observe_subnet,
        "monitoring_runtime_monitoring_subnet": monitor_subnet, "monitoring_runtime_prometheus_port": prom_port,
        "monitoring_runtime_grafana_port": grafana_port, "monitoring_runtime_oidc_client_secret": oidc_secret,
        "monitoring_runtime_agent_token": agent_token, "monitoring_runtime_grafana_password": state["grafana_password"],
        "monitoring_runtime_owner": runtime_owner, "monitoring_runtime_owner_uid": runtime_owner_uid,
        "monitoring_runtime_secret_group": runtime_secret_group,
    }
    vars_file.write_text(json.dumps(vars_data))
    vars_file.chmod(0o600)
    evidence_dir = ROOT / "acceptance-evidence" / f"phase44c4a2-runtime-{run_id}-20261218"
    evidence_dir.mkdir(parents=True, exist_ok=False)
    checks = {}
    stage = "application-compose-validation"
    started = datetime.now(timezone.utc).isoformat()
    keep = True
    secrets_to_redact = [state[key] for key in ("app_password", "redis_password", "db_password", "grafana_password", "prom_client_secret", "synthetic_agent_token", "agent_reader_password")]
    result = {"status": "RUNNING", "application_project": app_project, "monitoring_project": monitor_project,
              "application_subnets": {"streaming": app_subnet, "monitoring": monitor_subnet, "application_observe": observe_subnet},
              "image_ids": image_ids, "checks": checks, "started_at": started}
    try:
        stage = "start-isolated-streaming-services"
        compose_text_file = app.DIR / "compose.yml"
        compose(app_project, app.DIR / "acceptance.env", compose_text_file, "config", "--quiet")
        compose(app_project, app.DIR / "acceptance.env", compose_text_file, "up", "-d", "--pull", "never", "postgres", "redis", "hls-origin", "mediamtx", "source-a", "stream-a", "video-ingest-agent", timeout=300)
        for service in ("postgres", "redis", "hls-origin", "stream-a", "video-ingest-agent"):
            deadline = time.monotonic() + 300
            container = f"{app_project}-{service}-1"
            while time.monotonic() < deadline:
                status = run(["docker", "inspect", "--format", "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}", container], check=False)
                if status.returncode == 0 and status.stdout.strip() in ("healthy", "running"):
                    break
                if status.returncode == 0 and status.stdout.strip() in ("unhealthy", "exited", "dead"):
                    raise RuntimeError(f"Streaming service {service} failed readiness")
                time.sleep(1)
            else:
                raise RuntimeError(f"Streaming service {service} readiness timed out")
        app.seed_database(state)
        compose(app_project, app.DIR / "acceptance.env", compose_text_file, "up", "-d", "--pull", "never", "stream-b", "camera-gateway", "edge-collector", "nginx-edge", timeout=240)
        for service in ("stream-b", "camera-gateway", "nginx-edge"):
            wait_until(lambda service=service: run(["docker", "inspect", "--format", "{{.State.Health.Status}}", f"{app_project}-{service}-1"], check=False).stdout.strip() == "healthy", service + " readiness", timeout=240)

        # The monitoring-only Ansible playbook creates its two networks and services, then calls the real helper attachment.
        stage = "ansible-monitoring-runtime-deploy"
        run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(ROOT / "deploy/ansible/deploy-streaming-monitoring.yml"), "-e", "@" + str(vars_file)], timeout=600, env=ansible_env)
        checks["ansible_monitoring_runtime_deploy"] = "PASS"
        prom_url, grafana_url = "http://prometheus:9090", "http://grafana:3000"
        stage = "stream-service-oauth-scrape"
        wait_for_target(prom_url, "stream-service", "Stream Service OAuth target UP")
        checks["stream_service_oauth_scrape_up"] = "PASS"
        stage = "agent-bearer-scrape"
        wait_for_target(prom_url, "video-ingest-agent", "Rust Agent Bearer target UP")
        checks["rust_agent_bearer_scrape_up"] = "PASS"
        checks["single_independent_prometheus_both_targets"] = "PASS" if len(target_health(prom_url, "stream-service")) == 1 and len(target_health(prom_url, "video-ingest-agent")) == 1 else "FAIL"

        # Require both current Stream Service scraping and protected Agent authentication before workload checks.
        agent_url = f"http://127.0.0.1:{run(['docker','compose','-p',app_project,'--env-file',str(app.DIR/'acceptance.env'),'-f',str(compose_text_file),'port','video-ingest-agent','8098']).stdout.strip().rsplit(':',1)[1]}"
        unauth_status, _ = http_json(agent_url + "/metrics")
        auth_status, exposition = http_json(agent_url + "/metrics", token=state["synthetic_agent_token"])
        if unauth_status != 401 or auth_status != 200:
            raise RuntimeError("Agent metrics authentication did not enforce the synthetic Bearer token")
        checks["agent_metrics_bearer_authentication"] = "PASS"

        # Run an FFmpeg pipeline against the project-local synthetic RTSP source and require scraped camera metrics.
        stage = "ffmpeg-runtime-metrics"
        camera_id = str(uuid.uuid4())
        pipeline = {"cameraId": camera_id, "rtspUrl": "rtsp://mediamtx:8554/source-a",
                    "output": {"type": "RTSP", "url": f"rtsp://mediamtx:8554/{camera_id}"},
                    "outputProbeUrl": f"rtsp://acceptance-reader:synthetic-only@mediamtx:8554/{camera_id}", "reconnect": True}
        status, _ = http_json(agent_url + "/v1/pipelines", method="POST", body=pipeline, token=state["synthetic_agent_token"])
        if status not in (200, 201, 202):
            raise RuntimeError("Synthetic FFmpeg pipeline was not admitted")
        wait_until(lambda: f'video_ingest_camera_published_output_ready{{camera_id="{camera_id}"}} 1' in http_json(agent_url + "/metrics", token=state["synthetic_agent_token"])[1].decode(), "FFmpeg output ready", 90)
        wait_until(lambda: bool(prom_query(prom_url, f'video_ingest_camera_process_resident_memory_bytes{{camera_id="{camera_id}"}}')), "scraped FFmpeg resource sample", 90)
        checks["ffmpeg_metric_samples_scraped"] = "PASS"

        stage = "authorized-hls-playback"
        stream_url = f"http://127.0.0.1:{run(['docker','compose','-p',app_project,'--env-file',str(app.DIR/'acceptance.env'),'-f',str(compose_text_file),'port','stream-a','8094']).stdout.strip().rsplit(':',1)[1]}"
        camera_gateway_port = run(["docker", "compose", "-p", app_project, "--env-file", str(app.DIR / "acceptance.env"), "-f", str(compose_text_file), "port", "nginx-edge", "8080"]).stdout.strip().rsplit(":", 1)[1]
        app.EDGE_BASE = "http://127.0.0.1:" + camera_gateway_port
        session = app.app_admit(stream_url, state["public_a"])
        segment = app.app_hls(stream_url, state["public_a"], "segment_0001.ts", session["token"])
        if len(segment) != state["segment_size"]:
            raise RuntimeError("Authorized HLS playback body size did not match the synthetic segment")
        checks["authorized_hls_playback"] = "PASS"
        wait_until(lambda: bool(prom_query(prom_url, "streaming_playback_application_served_bytes_total")), "playback metric sample", 40)
        checks["stream_service_playback_metric_sample"] = "PASS"

        stage = "grafana-camera-telemetry-queries"
        health_code, _ = monitor_http_json("grafana", grafana_url + "/api/health")
        ds_code, ds_body = monitor_http_json("grafana", grafana_url + "/api/datasources/uid/prometheus/health", basic=("admin", state["grafana_password"]))
        if health_code != 200 or ds_code != 200 or json.loads(ds_body).get("status") != "OK":
            raise RuntimeError("Grafana datasource health did not pass")
        dashboard_code, dashboard_raw = monitor_http_json("grafana", grafana_url + "/api/dashboards/uid/streaming-camera-telemetry", basic=("admin", state["grafana_password"]))
        dashboard = json.loads(dashboard_raw).get("dashboard", {}) if dashboard_code == 200 else {}
        if dashboard.get("uid") != "streaming-camera-telemetry":
            raise RuntimeError("Provisioned Camera Telemetry dashboard is unavailable")
        grafana_queries = {}
        required_grafana_panels = {"Application-served HLS traffic", "FFmpeg resident memory"}
        for panel in dashboard.get("panels", []):
            if panel.get("title") not in required_grafana_panels:
                continue
            for target in panel.get("targets", []):
                expr = target.get("expr") or target.get("query")
                if not expr:
                    continue
                expr = (expr.replace("${camera_id}", camera_id).replace("$camera_id", camera_id)
                        .replace("${camera}", camera_id).replace("$camera", camera_id))
                frames, count = grafana_query(grafana_url, state["grafana_password"], expr)
                grafana_queries[panel.get("title", target.get("refId", "panel"))] = {"frames": count, "status": "PASS" if frames else "EMPTY"}
        required = {"video_ingest_camera_process_resident_memory_bytes", "streaming_playback_application_served_bytes_total"}
        for metric in required:
            if not prom_query(prom_url, metric):
                raise RuntimeError("Required playback/FFmpeg Prometheus metric is missing")
        checks["grafana_camera_telemetry_queries"] = "PASS" if set(grafana_queries) == required_grafana_panels and all(v["status"] == "PASS" for v in grafana_queries.values()) else "FAIL"
        if checks["grafana_camera_telemetry_queries"] != "PASS":
            raise RuntimeError("One or more Camera Telemetry dashboard queries returned no frames")

        net = docker_json(["network", "inspect", app_net])[0]
        member_labels = {}
        for item in (net.get("Containers") or {}).values():
            cid = item.get("Name")
            rec = docker_json(["inspect", cid])[0]
            labels = rec.get("Config", {}).get("Labels", {})
            member_labels[labels.get("com.docker.compose.project", "unknown") + "/" + labels.get("com.docker.compose.service", "unknown")] = sorted(rec.get("NetworkSettings", {}).get("Networks", {}).get(app_net, {}).get("Aliases", []))
        if f"{monitor_project}/prometheus" not in member_labels or f"{app_project}/stream-a" not in member_labels or f"{app_project}/video-ingest-agent" not in member_labels:
            raise RuntimeError("Monitoring application network membership did not match the expected isolated projects")
        checks["monitoring_network_attachment"] = "PASS"

        # Scrape returns after a monitoring-only Prometheus stop/start; authorized HLS stays independent of Prometheus.
        stage = "playback-during-prometheus-outage"
        compose(monitor_project, monitor_dir / "monitor.env", runtime_compose, "stop", "prometheus")
        outage_segment = app.app_hls(stream_url, state["public_a"], "segment_0001.ts", session["token"])
        if len(outage_segment) != state["segment_size"]:
            raise RuntimeError("Authorized HLS playback failed during Prometheus outage")
        checks["playback_during_prometheus_outage"] = "PASS"
        compose(monitor_project, monitor_dir / "monitor.env", runtime_compose, "start", "prometheus")
        wait_until(lambda: len(target_health(prom_url, "stream-service")) == 1 and target_health(prom_url, "stream-service")[0].get("health") == "up" and len(target_health(prom_url, "video-ingest-agent")) == 1 and target_health(prom_url, "video-ingest-agent")[0].get("health") == "up", "scrapes recover after Prometheus restart", 120)
        checks["scrape_recovery_after_prometheus_restart"] = "PASS"

        # Exercise the same monitoring-only Ansible rollback: baseline config, target detach, exact Prometheus restart.
        stage = "ansible-monitoring-rollback"
        vars_data["monitoring_action"] = "runtime-rollback"
        vars_file.write_text(json.dumps(vars_data)); vars_file.chmod(0o600)
        run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(ROOT / "deploy/ansible/deploy-streaming-monitoring.yml"), "-e", "@" + str(vars_file)], timeout=300, env=ansible_env)
        net_after = docker_json(["network", "inspect", app_net])[0]
        remaining_app = []
        for cid in (net_after.get("Containers") or {}):
            rec = docker_json(["inspect", cid])[0]
            if rec.get("Config", {}).get("Labels", {}).get("com.docker.compose.project") == app_project:
                remaining_app.append(cid)
        if remaining_app:
            raise RuntimeError("Ansible rollback left application containers attached to monitoring network")
        cfg_after = (monitoring_root / "prometheus.yml").read_text()
        if "job_name: video-ingest-agent" in cfg_after or "job_name: stream-service" in cfg_after:
            raise RuntimeError("Ansible rollback did not restore baseline Prometheus configuration")
        checks["monitoring_configuration_and_network_rollback"] = "PASS"
        result.update({"status": "PASS", "checks": checks, "grafana_queries": grafana_queries,
            "ffmpeg_camera_id_recorded": False, "authenticated_jobs": ["stream-service", "video-ingest-agent"],
            "hls_segment_bytes": len(segment), "outage_hls_segment_bytes": len(outage_segment),
            "rollback_application_members_remaining": len(remaining_app), "volumes_deleted": False,
            "finished_at": datetime.now(timezone.utc).isoformat()})
        evidence = evidence_dir / "runtime-evidence.json"
        evidence.write_text(json.dumps(result, indent=2) + "\n")
        evidence.chmod(0o600)
        print(json.dumps({"status": "PASS", "checks": checks, "evidence": str(evidence),
                          "application_project": app_project, "monitoring_project": monitor_project}, sort_keys=True))
        keep = False
    except Exception as error:
        safe_reason = str(error)
        for secret in secrets_to_redact:
            if secret:
                safe_reason = safe_reason.replace(secret, "[REDACTED]")
        safe_reason = safe_reason[:500]
        result.update({"status": "FAIL", "reason": safe_reason, "error_type": type(error).__name__,
                       "stage": stage, "checks": checks,
                       "finished_at": datetime.now(timezone.utc).isoformat()})
        diagnostics = sanitized_diagnostics(evidence_dir, (app_project, monitor_project), secrets_to_redact)
        result["diagnostics"] = diagnostics
        failure_evidence = evidence_dir / "runtime-evidence.json"
        failure_evidence.write_text(json.dumps(result, indent=2) + "\n")
        failure_evidence.chmod(0o600)
        print(json.dumps({"status": "FAIL", "reason": safe_reason, "stage": stage, "checks": checks,
                          "diagnostics": diagnostics, "projects_retained": True}, sort_keys=True))
        return 1
    finally:
        if not keep and not args.no_cleanup_on_success:
            for project, env, compose_path in ((app_project, app.DIR / "acceptance.env", app.DIR / "compose.yml"),
                                               (monitor_project, monitor_dir / "monitor.env", runtime_compose)):
                cleanup = compose(project, env, compose_path, "down", "--remove-orphans", check=False)
                if cleanup.returncode:
                    print(json.dumps({"cleanup": "FAIL", "project": project, "volumes_deleted": False}))
                else:
                    print(json.dumps({"cleanup": "PASS", "project": project, "volumes_deleted": False}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
