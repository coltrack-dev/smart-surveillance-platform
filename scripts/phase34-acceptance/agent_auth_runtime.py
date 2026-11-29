#!/usr/bin/env python3
"""Focused, loopback-only Phase 3.4B Ingest Agent runtime acceptance."""

import hashlib
import http.client
import json
import secrets
import subprocess
import time
import urllib.request
import uuid
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
IMAGE = "surveillance/video-ingest-agent:phase34b-final-20261129"
EVIDENCE = ROOT / "acceptance-evidence/phase34b-auth-20261129/evidence.jsonl"
EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
IMAGE_ID = subprocess.check_output(
    ["docker", "image", "inspect", IMAGE, "--format", "{{.Id}}"], text=True
).strip()
RUST_SHA256 = hashlib.sha256(
    (ROOT / "agents/video-ingest-agent/src/ffmpeg.rs").read_bytes()
).hexdigest()
RUN_ID = uuid.uuid4().hex[:10]
CONTAINERS = []
MARKERS = ["phase34b-source-user", "phase34b-source-secret", "phase34b-publish-user", "phase34b-publish-secret"]
NO_AUTH = object()


def record(check, passed, **details):
    row = {
        "check": check,
        "result": "PASS" if passed else "FAIL",
        "image_id": IMAGE_ID,
        "source_file_sha256": RUST_SHA256,
        **details,
    }
    with EVIDENCE.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, separators=(",", ":")) + "\n")
    if not passed:
        raise RuntimeError(f"acceptance failed: {check}")


def run_docker(*args):
    return subprocess.run(["docker", *args], check=True, text=True, capture_output=True).stdout.strip()


def start_container(label, mode, token=NO_AUTH):
    name = f"phase34b-auth-{RUN_ID}-{label}"
    args = ["run", "-d", "--name", name, "-p", "127.0.0.1::8098", "-e", f"AGENT_AUTH_MODE={mode}"]
    if token is not NO_AUTH:
        args += ["-e", f"AGENT_API_TOKEN={token}"]
    args.append(IMAGE)
    run_docker(*args)
    CONTAINERS.append(name)
    for _ in range(100):
        inspect = json.loads(run_docker("inspect", name))[0]
        bindings = inspect["NetworkSettings"]["Ports"].get("8098/tcp") or []
        if inspect["State"]["Running"] and bindings:
            port = int(bindings[0]["HostPort"])
            try:
                status, _, _ = request(port, "GET", "/health")
                if status == 200:
                    return name, port
            except (OSError, http.client.HTTPException):
                pass
        time.sleep(0.1)
    raise RuntimeError(f"container did not become ready: {label}")


def request(port, method, path, token=NO_AUTH, body=None, authorization=NO_AUTH):
    headers = {}
    if authorization is not NO_AUTH:
        headers["Authorization"] = authorization
    elif token is not NO_AUTH:
        headers["Authorization"] = f"Bearer {token}"
    data = None if body is None else json.dumps(body).encode()
    if data is not None:
        headers["Content-Type"] = "application/json"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers, method=method)
    try:
        with opener.open(req, timeout=3) as response:
            return response.status, response.read().decode(errors="replace"), response.headers
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode(errors="replace"), error.headers


def clean_scan(value):
    return not any(marker in value for marker in MARKERS)


def stop_container(name):
    state = json.loads(run_docker("inspect", name))[0]["State"]["Running"]
    if state:
        run_docker("stop", name)
    return not json.loads(run_docker("inspect", name))[0]["State"]["Running"]


try:
    configured = secrets.token_urlsafe(32)
    wrong = secrets.token_urlsafe(24)
    MARKERS.extend([configured, wrong])
    old_name, old_port = start_container("required-old", "required", configured)
    camera = str(uuid.uuid4())
    existing_payload = {
        "cameraId": camera,
        "rtspUrl": "rtsp://phase34b-source-user:phase34b-source-secret@127.0.0.1:1/no-source",
        "transport": "TCP",
        "videoMode": "COPY",
        "output": {"type": "RTSP", "url": "rtsp://phase34b-publish-user:phase34b-publish-secret@127.0.0.1:1/no-output"},
        "reconnect": False,
    }
    endpoint = f"/v1/pipelines/{camera}"
    denied = []
    for method, path, payload in (
        ("GET", "/v1/pipelines", None),
        ("GET", endpoint, None),
        ("DELETE", endpoint, None),
        ("POST", "/v1/pipelines", existing_payload),
    ):
        missing_status, missing_body, _ = request(old_port, method, path, body=payload)
        wrong_status, wrong_body, _ = request(old_port, method, path, wrong, body=payload)
        malformed_status, malformed_body, _ = request(old_port, method, path, body=payload, authorization="Bearer")
        denied.append([missing_status, wrong_status, malformed_status] == [401, 401, 401] and all(clean_scan(body) for body in (missing_body, wrong_body, malformed_body)))
    invalid_json_extraction_status, _, _ = request(old_port, "POST", "/v1/pipelines", body="invalid request shape")
    invalid_path_extraction_status, _, _ = request(old_port, "DELETE", "/v1/pipelines/not-a-uuid")
    status_missing_metrics, _, _ = request(old_port, "GET", "/metrics")
    status_wrong_metrics, _, _ = request(old_port, "GET", "/metrics", wrong)
    status_missing_hls, _, _ = request(old_port, "GET", "/hls/no-such-file/index.m3u8")
    status_wrong_hls, _, _ = request(old_port, "GET", "/hls/no-such-file/index.m3u8", wrong)
    status_correct, list_before, _ = request(old_port, "GET", "/v1/pipelines", configured)
    record(
        "required-auth-route-matrix",
        all(denied) and [status_missing_metrics, status_wrong_metrics, status_missing_hls, status_wrong_hls, invalid_json_extraction_status, invalid_path_extraction_status] == [401] * 6 and status_correct == 200 and list_before == "[]",
        route_count=len(denied), each_route_rejected_missing_incorrect_and_malformed_bearer=all(denied),
        unauthorized_start_rejected_before_body_extraction=(invalid_json_extraction_status == 401),
        unauthorized_stop_rejected_before_path_extraction=(invalid_path_extraction_status == 401),
        unauthorized_start_side_effects_absent=(list_before == "[]"),
        protected_statuses=[status_missing_metrics, status_wrong_metrics, status_missing_hls, status_wrong_hls],
        correct_list_status=status_correct,
    )

    status_start, start_body, _ = request(old_port, "POST", "/v1/pipelines", configured, existing_payload)
    start_json = json.loads(start_body)
    current_body = start_body
    for _ in range(30):
        status_get, current_body, _ = request(old_port, "GET", endpoint, configured)
        current_status = json.loads(current_body) if status_get == 200 else {}
        if status_get == 200 and current_status.get("outputUrl"):
            break
        time.sleep(0.1)
    unauthorized_stop, _, _ = request(old_port, "DELETE", endpoint, wrong)
    preserved_status, pipeline_body, _ = request(old_port, "GET", endpoint, configured)
    metrics_status, metrics_body, _ = request(old_port, "GET", "/metrics", configured)
    health_status, health_body, _ = request(old_port, "GET", "/health")
    ready_status, ready_body, _ = request(old_port, "GET", "/ready")
    stop_container(old_name)
    logs = run_docker("logs", old_name)
    secret_free = all(clean_scan(value) for value in (start_body, current_body, pipeline_body, metrics_body, logs))
    output_url = json.loads(pipeline_body).get("outputUrl", "") if preserved_status == 200 else ""
    source_free = "phase34b-source" not in pipeline_body and "phase34b-source" not in logs
    publish_free = "phase34b-publish" not in pipeline_body and "phase34b-publish" not in logs
    status_only = health_status == 200 and health_body == '{"status":"UP"}' and ready_status == 200 and json.loads(ready_body).keys() == {"status"}
    record(
        "pipeline-side-effects-and-secret-redaction",
        status_start in (200, 202) and preserved_status == 200 and unauthorized_stop == 401 and secret_free and source_free and publish_free and status_only and metrics_status == 200 and bool(output_url),
        authorized_start_status=status_start, unauthorized_stop_status=unauthorized_stop,
        existing_pipeline_survived_unauthorized_stop=(preserved_status == 200),
        source_url_redacted=source_free, publish_credentials_redacted=publish_free,
        responses_metrics_and_logs_redacted=secret_free, health_ready_status_only=status_only,
        metrics_authorized_status=metrics_status, output_url_present=bool(output_url),
    )

    rotated = secrets.token_urlsafe(32)
    MARKERS.append(rotated)
    new_name, new_port = start_container("required-rotated", "required", rotated)
    old_statuses = [
        request(new_port, "GET", "/v1/pipelines", configured)[0],
        request(new_port, "GET", endpoint, configured)[0],
        request(new_port, "DELETE", endpoint, configured)[0],
        request(new_port, "POST", "/v1/pipelines", configured, existing_payload)[0],
    ]
    new_payload = {
        "cameraId": str(uuid.uuid4()),
        "rtspUrl": "rtsp://127.0.0.1:1/no-source",
        "output": {"type": "HLS"},
        "reconnect": False,
    }
    new_camera_path = f"/v1/pipelines/{new_payload['cameraId']}"
    start_new, _, _ = request(new_port, "POST", "/v1/pipelines", rotated, new_payload)
    new_status, new_body, _ = request(new_port, "GET", "/v1/pipelines", rotated)
    get_new, _, _ = request(new_port, "GET", new_camera_path, rotated)
    stop_new, _, _ = request(new_port, "DELETE", new_camera_path, rotated)
    rotated_stopped = stop_container(new_name)
    record("retired-bearer-rejected-after-agent-reconfiguration", old_statuses == [401] * 4 and [start_new, new_status, get_new, stop_new] == [202, 200, 200, 200] and rotated_stopped,
           retired_bearer_route_statuses=old_statuses, replacement_bearer_route_statuses=[start_new, new_status, get_new, stop_new], replacement_container_stopped=rotated_stopped)

    legacy_name, legacy_port = start_container("legacy-open", "legacy")
    legacy_status, legacy_body, _ = request(legacy_port, "GET", "/v1/pipelines")
    stop_container(legacy_name)
    legacy_logs = run_docker("logs", legacy_name)
    record("explicit-legacy-mode-without-token", legacy_status == 200 and legacy_body == "[]" and "endpoints are unauthenticated" in legacy_logs,
           unauthenticated_list_status=legacy_status, startup_warning_observed=True)

    legacy_token = secrets.token_urlsafe(32)
    MARKERS.append(legacy_token)
    legacy_token_name, legacy_token_port = start_container("legacy-token", "legacy", legacy_token)
    legacy_missing, _, _ = request(legacy_token_port, "GET", "/v1/pipelines")
    legacy_valid, legacy_valid_body, _ = request(legacy_token_port, "GET", "/v1/pipelines", legacy_token)
    legacy_token_stopped = stop_container(legacy_token_name)
    record("explicit-legacy-mode-with-configured-token", legacy_missing == 401 and legacy_valid == 200 and legacy_valid_body == "[]" and legacy_token_stopped,
           missing_bearer_status=legacy_missing, configured_bearer_status=legacy_valid, container_stopped=legacy_token_stopped)
finally:
    for container in CONTAINERS:
        try:
            stop_container(container)
        except Exception:
            pass
        try:
            run_docker("rm", container)
        except Exception:
            pass
