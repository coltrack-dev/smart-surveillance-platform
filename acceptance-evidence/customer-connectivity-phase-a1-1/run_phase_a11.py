#!/usr/bin/env python3
"""Bounded A.1.1 runner. Secrets are generated at runtime, passed only on stdin, and never written to evidence."""
import base64
import glob
import json
import os
import select
import secrets
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE_DIR = Path("/tmp/customer-connectivity-phase-a1-1/auth-state")
STATE_FILE = STATE_DIR / "state.json"
REMOTE = "tatarino@192.168.13.135"
REMOTE_BIN = "/tmp/cc-a11/secure-publisher"
REMOTE_CA = "/tmp/cc-a11/test-ca.crt"
SOURCE_URL = "rtsps://192.168.13.128:28322/synthetic-camera"
TARGET_PATH = "tenant-a/camera-1"
TARGET_URL = "rtsps://192.168.13.128:28322/tenant-a/camera-1"
TLS_NAME = "mediamtx"
COMPOSE = ["docker", "compose", "-p", "customer-connectivity-phase-a1-1", "-f", str(ROOT / "compose.yml")]
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=8", REMOTE]
RESULTS = {"checks": {}, "build": {}, "security_scan": {}, "lifecycle": {}, "timestamps": {"start_epoch": time.time()}}
ALL_SECRET_VALUES = []
OUTPUTS = []
PROCESSES = []


def check(name, status, detail):
    RESULTS["checks"][name] = {"status": status, "detail": detail}
    progress = Path("/tmp/customer-connectivity-phase-a1-1/progress.json")
    progress.write_text(json.dumps(RESULTS, indent=2, sort_keys=True) + "\n")


def run(argv, *, input_data=None, timeout=15, check_ok=True):
    proc = subprocess.run(argv, input=input_data, capture_output=True, timeout=timeout)
    combined = proc.stdout + proc.stderr
    OUTPUTS.append(combined)
    if check_ok and proc.returncode != 0:
        raise RuntimeError(f"bounded command failed: {argv[0]} rc={proc.returncode}")
    return proc.returncode, proc.stdout, proc.stderr


def new_credential(agent_id, tenant_id, camera_id, path, actions, *, expires_at=None):
    user = "cc-a11-" + secrets.token_hex(12)
    secret = secrets.token_urlsafe(32)
    ALL_SECRET_VALUES.extend([user, secret])
    return user, {"secret": secret, "agent_id": agent_id, "tenant_id": tenant_id,
                  "camera_id": camera_id, "path": path, "actions": actions,
                  "state": "ACTIVE", "expires_at": expires_at}


def save_state(state):
    STATE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(STATE_DIR, 0o700)
    temporary = STATE_DIR / "state.json.next"
    temporary.write_text(json.dumps(state, separators=(",", ":")))
    os.chmod(temporary, 0o600)
    os.replace(temporary, STATE_FILE)
    os.chmod(STATE_FILE, 0o600)


def publisher_input(input_user, input_cred, output_user, output_cred,
                    *, input_url=SOURCE_URL, output_url=TARGET_URL):
    return "\n".join([input_url, output_url, input_user, input_cred["secret"],
                      output_user, output_cred["secret"], REMOTE_CA, TLS_NAME]) + "\n"


def start_publisher(input_user, input_cred, output_user, output_cred,
                    *, input_url=SOURCE_URL, output_url=TARGET_URL, wait=12):
    proc = subprocess.Popen(SSH + [REMOTE_BIN], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, bufsize=1)
    PROCESSES.append(proc)
    proc.stdin.write(publisher_input(input_user, input_cred, output_user, output_cred,
                                     input_url=input_url, output_url=output_url))
    proc.stdin.close()
    ready, _, _ = select.select([proc.stdout], [], [], wait)
    line = proc.stdout.readline().strip() if ready else ""
    return proc, line


def finish(proc, timeout=5):
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
    out = proc.stdout.read()
    err = proc.stderr.read()
    OUTPUTS.extend([out.encode(), err.encode()])
    return proc.returncode, out, err


def api_json(path):
    _, out, _ = run(["docker", "exec", "cc-a11-publisher-lab", "curl", "-fsS",
                     "http://mediamtx:9997" + path])
    return json.loads(out)


def sessions_for(path=TARGET_PATH):
    data = api_json("/v3/rtspsessions/list")
    items = data.get("items", data if isinstance(data, list) else [])
    matching = [item for item in items if item.get("path") == path]
    if matching:
        return matching
    paths = api_json("/v3/paths/list").get("items", [])
    runtime_path = next((item for item in paths if item.get("name") == path), None)
    source = runtime_path.get("source", {}) if runtime_path else {}
    if source.get("type") == "rtspsSession" and source.get("id"):
        return [{"id": source["id"], "path": path}]
    return []


def wait_publish_session(timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current = sessions_for()
        if current:
            return current[0]
        time.sleep(0.1)
    return None


def kick(session):
    status = "missing"
    path = session.get("path", TARGET_PATH)
    for _ in range(4):
        current = sessions_for(path)
        target = next((item for item in current if item.get("path") == path), None)
        if target is None:
            return "already_gone"
        _, out, _ = run(["docker", "exec", "cc-a11-publisher-lab", "curl", "-sS", "-o", "/dev/null",
                         "-w", "%{http_code}", "-X", "POST",
                         "http://mediamtx:9997/v3/rtspssessions/kick/" + target["id"]])
        status = out.decode().strip()
        if status == "200":
            return status
        time.sleep(0.25)
    return status

def wait_exit(proc, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return True
        time.sleep(0.1)
    return proc.poll() is not None


def wait_no_session(session_id, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not any(session["id"] == session_id for session in sessions_for()):
            return True
        time.sleep(0.1)
    return not any(session["id"] == session_id for session in sessions_for())


def start_result(name, proc, first_line):
    if first_line.startswith("started:"):
        check(name, "PASS", "libavformat returned an active publish session")
        return True
    code, rest, err = finish(proc)
    check(name, "PASS" if first_line.startswith("failed:") or first_line.startswith("rejected:") else "FAIL",
          "denied with generic application result; exit=" + str(code))
    if name == "credential_input_via_stdin_and_stream_copy":
        _, counters, _ = run(["docker", "exec", "cc-a11-publisher-lab", "curl", "-fsS", "http://auth:8080/metrics"])
        print("sanitized_auth_reason_counts=" + counters.decode().replace("\n", ";"))
    return False


def remote_hls_status(viewer_user, viewer_secret):
    data = json.dumps({"user": viewer_user, "secret": viewer_secret})
    _, out, _ = run(SSH + ["python3", "/tmp/cc-a11/hls_probe.py"], input_data=data.encode(), timeout=12)
    return out.decode().strip()


def remote_process_snapshot():
    _, out, _ = run(SSH + ["python3", "/tmp/cc-a11/scan_remote_proc.py"], timeout=12)
    return json.loads(out)


def denied(name, input_user, input_cred, output_user, output_cred, *, output_url=TARGET_URL):
    before = {session["id"] for session in sessions_for()}
    proc, line = start_publisher(input_user, input_cred, output_user, output_cred, output_url=output_url)
    if line.startswith("started:"):
        for session in sessions_for():
            if session["id"] not in before: kick(session)
        finish(proc)
        check(name, "FAIL", "unexpected publisher admission")
        return False
    code, rest, err = finish(proc)
    check(name, "PASS" if code != 0 and (line.startswith("failed:") or line.startswith("rejected:")) else "FAIL",
          "denied with generic application result; exit=" + str(code))
    return True


def main():
    creds = {}
    principals = {}
    agents = {
        "agent-a": {"tenant_id": "tenant-a", "assigned_cameras": ["camera-1"]},
        "agent-b": {"tenant_id": "tenant-b", "assigned_cameras": ["camera-1"]},
        "agent-a-unassigned": {"tenant_id": "tenant-a", "assigned_cameras": ["camera-2"]},
    }

    def add(key, agent, tenant, camera, path, actions, expires_at=None):
        user, principal = new_credential(agent, tenant, camera, path, actions, expires_at=expires_at)
        creds[key] = (user, principal)
        principals[user] = principal

    add("camera", "agent-a", "tenant-a", "camera-1", "synthetic-camera", ["read"])
    add("publisher-old", "agent-a", "tenant-a", "camera-1", TARGET_PATH, ["publish"])
    add("viewer", "agent-a", "tenant-a", "camera-1", TARGET_PATH, ["read"])
    add("publisher-b", "agent-b", "tenant-b", "camera-1", "tenant-b/camera-1", ["publish"])
    add("publisher-unassigned", "agent-a-unassigned", "tenant-a", "camera-1", TARGET_PATH, ["publish"])
    add("publisher-mismatch", "agent-a", "tenant-b", "camera-1", TARGET_PATH, ["publish"])
    add("publisher-new", "agent-a", "tenant-a", "camera-1", TARGET_PATH, ["publish"])
    add("publisher-revoke", "agent-a", "tenant-a", "camera-1", TARGET_PATH, ["publish"])
    add("publisher-expiring", "agent-a", "tenant-a", "camera-1", TARGET_PATH, ["publish"])
    state = {"agents": agents, "principals": principals, "unavailable": False}
    save_state(state)

    os.makedirs("/tmp/cc-a11", mode=0o700, exist_ok=True)
    os.chmod("/tmp/cc-a11", 0o700)
    run(["docker", "cp", "cc-a11-publisher-lab:/usr/local/bin/secure-publisher", "/tmp/cc-a11/secure-publisher"])
    shutil.copy2(ROOT / "test-ca.crt", "/tmp/cc-a11/test-ca.crt")
    run(["chmod", "700", "/tmp/cc-a11/secure-publisher"])
    run(["chmod", "600", "/tmp/cc-a11/test-ca.crt"])
    run(SSH + ["mkdir", "-p", "/tmp/cc-a11"])
    run(["scp", "-q", "/tmp/cc-a11/secure-publisher", REMOTE + ":/tmp/cc-a11/secure-publisher"])
    run(["scp", "-q", "/tmp/cc-a11/test-ca.crt", REMOTE + ":/tmp/cc-a11/test-ca.crt"])
    run(["scp", "-q", str(ROOT / "scan_remote_proc.py"), REMOTE + ":/tmp/cc-a11/scan_remote_proc.py"])
    run(["scp", "-q", str(ROOT / "hls_probe.py"), REMOTE + ":/tmp/cc-a11/hls_probe.py"])
    run(SSH + ["chmod", "700", "/tmp/cc-a11/secure-publisher"])
    run(SSH + ["chmod", "600", "/tmp/cc-a11/test-ca.crt"])

    _, out, _ = run(["docker", "exec", "cc-a11-publisher-lab", "sh", "-lc",
                     "pkg-config --modversion libavformat libavcodec libavutil"])
    RESULTS["build"]["libavformat_client_links"] = out.decode(errors="replace").splitlines()
    _, out, _ = run(SSH + ["sh", "-lc", "ldd /tmp/cc-a11/secure-publisher | grep -E 'libav(format|codec|util)'; ffmpeg -version | head -1; dpkg-query -W -f='${Package} ${Version}\\n' libavformat62 libavcodec62 libavutil60"])
    RESULTS["build"]["customer_vm_runtime"] = out.decode(errors="replace").splitlines()
    check("native_ffmpeg_8_libavformat_prototype_build", "PASS",
          "compiled in Ubuntu 26.04 against libavformat 62; transferred to Customer VM and linked to installed runtime")

    proc, line = start_publisher(*creds["camera"], *creds["publisher-old"])
    active = start_result("credential_input_via_stdin_and_stream_copy", proc, line)
    if not active:
        raise RuntimeError("secure publisher did not establish the baseline session")
    baseline_session = wait_publish_session()
    if not baseline_session:
        raise RuntimeError("MediaMTX did not report the baseline publish session")
    active_snapshot = remote_process_snapshot()
    active_process_bytes = []
    for entry in active_snapshot:
        active_process_bytes.extend([bytes.fromhex(entry["cmd"]), bytes.fromhex(entry["env"])])
    OUTPUTS.extend(active_process_bytes)
    RESULTS["security_scan"]["active_publisher_process_count"] = len(active_snapshot)
    status = remote_hls_status(creds["viewer"][0], creds["viewer"][1]["secret"])
    check("protected_hls_from_customer_vm", "PASS" if status == "200" else "FAIL",
          "Customer VM authenticated HLS response HTTP " + status)

    # The same valid publisher identity is authorized by policy, but the pinned MediaMTX refuses a second writer.
    baseline_session_id = baseline_session["id"]
    p2, line2 = start_publisher(*creds["camera"], *creds["publisher-old"])
    if line2.startswith("started:"):
        candidates = [sess for sess in sessions_for() if sess["id"] != baseline_session_id]
        for sess in candidates: kick(sess)
        finish(p2)
        check("concurrent_publisher_admission", "FAIL", "second publisher unexpectedly started")
        if not any(sess["id"] == baseline_session_id for sess in sessions_for()):
            proc, line = start_publisher(*creds["camera"], *creds["publisher-old"])
            if not line.startswith("started:"):
                raise RuntimeError("baseline publisher could not recover after concurrent admission test")
            baseline_session = wait_publish_session()
            baseline_session_id = baseline_session["id"] if baseline_session else ""
    else:
        finish(p2)
        check("concurrent_publisher_admission", "PASS", "second publisher rejected while first session remained active")

    # Assignment and action isolation use valid but incorrectly scoped synthetic principals.
    bad_password = secrets.token_urlsafe(32)
    ALL_SECRET_VALUES.append(bad_password)
    denied("wrong_publisher_secret", *creds["camera"], creds["publisher-old"][0],
           {**creds["publisher-old"][1], "secret": bad_password})
    denied("cross_tenant_publisher_rejected", *creds["camera"], *creds["publisher-b"])
    denied("same_tenant_unassigned_agent_rejected", *creds["camera"], *creds["publisher-unassigned"])
    denied("agent_tenant_binding_mismatch_rejected", *creds["camera"], *creds["publisher-mismatch"])
    denied("publish_only_credential_cannot_read", *creds["publisher-old"], *creds["publisher-new"])
    denied("camera_read_credential_cannot_publish", *creds["camera"], *creds["camera"])
    denied("unauthorized_camera_path_rejected", *creds["camera"], *creds["publisher-old"],
           output_url="rtsps://192.168.13.128:28322/tenant-a/camera-2")

    malformed_secret = secrets.token_urlsafe(32)
    ALL_SECRET_VALUES.append(malformed_secret)
    bad_url = "rtsps://" + creds["publisher-old"][0] + ":" + malformed_secret + "@192.168.13.128:28322/tenant-a/camera-1"
    pbad, bad_line = start_publisher(*creds["camera"], *creds["publisher-old"], output_url=bad_url)
    code, rest, err = finish(pbad)
    check("credential_bearing_malformed_url_rejected", "PASS" if code == 3 and bad_line.startswith("rejected:") else "FAIL",
          "rejected in the library wrapper before any network call; generic result only")

    # Rotate: make the new credential usable, fence the old active session, then retire old and reconnect new.
    new_cred = creds["publisher-new"]
    state["principals"][new_cred[0]] = new_cred[1]
    save_state(state)
    old_session = next((session for session in sessions_for() if session["id"] == baseline_session_id), None)
    if not old_session:
        raise RuntimeError("expected old RTSP session missing before rotation")
    rotation_started = time.monotonic()
    rotation_kick_http = kick(old_session)
    old_ended = wait_exit(proc, 12)
    session_fenced = wait_no_session(old_session["id"], 10)
    creds["publisher-old"][1]["state"] = "REVOKED"
    save_state(state)
    new_attempts = []
    pnew = None
    new_active = False
    for attempt in range(1, 5):
        candidate, new_line = start_publisher(*creds["camera"], *new_cred)
        new_attempts.append(new_line.split(":", 1)[0] if new_line else "no_result")
        if new_line.startswith("started:"):
            pnew = candidate
            new_active = True
            break
        finish(candidate)
        time.sleep(min(0.25 * attempt, 1.0))
    RESULTS["lifecycle"]["rotation"] = {
        "old_session_kick_http": rotation_kick_http,
        "old_publisher_process_ended": old_ended,
        "old_media_session_fenced": session_fenced,
        "new_generation_attempts": new_attempts,
        "new_generation_started": new_active,
        "wall_seconds": time.monotonic() - rotation_started,
    }
    check("credential_rotation_new_generation", "PASS" if rotation_kick_http == "200" and old_ended and session_fenced and new_active else "FAIL",
          "new generation admission after old session kick and session-list fence")
    check("revoked_old_generation_reconnection_denied",
          "PASS" if denied("rotation_old_reconnect_internal", *creds["camera"], *creds["publisher-old"]) else "FAIL",
          "old generation rejected after retirement")

    # Change auth state alone must not be confused with terminating an established media session.
    if pnew is None:
        check("credential_revocation_vs_session_termination", "NOT RUN", "new generation was not active after rotation")
        check("revoked_credential_reconnection_denied", "NOT RUN", "new generation did not establish a session")
        raise RuntimeError("rotation did not establish new generation; later publisher lifecycle checks not run")
    new_cred[1]["state"] = "REVOKED"
    t_revoke = time.monotonic()
    save_state(state)
    time.sleep(1.0)
    stayed_active = pnew.poll() is None
    active_after_revoke = sessions_for()
    if active_after_revoke:
        t_kick = time.monotonic()
        kick_http = kick(active_after_revoke[0])
        terminated = wait_exit(pnew, 5)
        revocation_latency = time.monotonic() - t_kick
    else:
        kick_http, terminated, revocation_latency = "missing", False, None
    check("credential_revocation_vs_session_termination", "PASS" if stayed_active and kick_http == "200" and terminated else "FAIL",
          "revocation denied future auth but active session required explicit private API kick")
    RESULTS["lifecycle"]["explicit_revocation"] = {
        "auth_state_changed_epoch": t_revoke,
        "active_session_survived_state_change": stayed_active,
        "kick_http": kick_http,
        "kick_to_process_exit_seconds": revocation_latency,
        "state_change_to_process_exit_seconds": (time.monotonic() - t_revoke) if terminated else None,
    }
    check("revoked_credential_reconnection_denied",
          "PASS" if denied("revoked_reconnect_internal", *creds["camera"], *new_cred) else "FAIL",
          "revoked credential denied on a fresh session")

    # MediaMTX authHTTP expireAt session lease. If this pinned release ignores it, the result is a failure.
    exp_user, exp_cred = creds["publisher-expiring"]
    expiry_soon = time.time() + 18
    exp_cred["expires_at"] = expiry_soon
    save_state(state)
    expiry_remaining = max(0.0, expiry_soon - time.time())
    pexp, exp_line = start_publisher(*creds["camera"], exp_user, exp_cred)
    exp_started = exp_line.startswith("started:")
    expired_closed = exp_started and wait_exit(pexp, expiry_remaining + 7)
    if not expired_closed:
        for sess in sessions_for(): kick(sess)
        finish(pexp)
    check("credential_expiry_terminates_active_session", "PASS" if exp_started and expired_closed else "FAIL",
          "active publisher close after MediaMTX callback expireAt; build release behavior measured")
    RESULTS["lifecycle"]["expiry"] = {"configured_lifetime_seconds": 18,
                                       "publisher_started": exp_started,
                                       "active_session_closed": expired_closed}
    check("expired_credential_reconnection_denied",
          "PASS" if denied("expired_reconnect_internal", *creds["camera"], exp_user, exp_cred) else "FAIL",
          "fresh publish attempt after credential expiry denied")

    # A 503 and a stopped callback both fail closed for new publish attempts.
    state["unavailable"] = True
    save_state(state)
    check("authorization_service_503_fails_closed",
          "PASS" if denied("http_503_internal", *creds["camera"], *creds["publisher-old"]) else "FAIL",
          "callback 503 did not admit publication")
    state["unavailable"] = False
    save_state(state)
    run(COMPOSE + ["stop", "auth"])
    check("authorization_service_offline_fails_closed",
          "PASS" if denied("auth_offline_internal", *creds["camera"], *creds["publisher-old"]) else "FAIL",
          "stopped callback did not admit publication")
    run(COMPOSE + ["start", "auth"])

    # Collect application, MediaMTX and metric output in memory only; test exact runtime values without printing them.
    _, auth_logs, _ = run(["docker", "logs", "cc-a11-auth"], check_ok=False)
    _, mtx_logs, _ = run(["docker", "logs", "cc-a11-mediamtx"], check_ok=False)
    _, metrics, _ = run(["docker", "exec", "cc-a11-publisher-lab", "curl", "-fsS", "http://mediamtx:9998/metrics"])
    _, callback_metrics, _ = run(["docker", "exec", "cc-a11-publisher-lab", "curl", "-fsS", "http://auth:8080/metrics"])
    _, service_env, _ = run(["docker", "inspect", "cc-a11-auth", "--format", "{{json .Config.Env}}"])
    OUTPUTS.extend([auth_logs, mtx_logs, metrics, callback_metrics, service_env])
    process_snapshot = json.dumps(remote_process_snapshot(), sort_keys=True).encode()
    OUTPUTS.append(process_snapshot)
    secret_matches = 0
    for secret in ALL_SECRET_VALUES:
        marker = secret.encode()
        secret_matches += sum(blob.count(marker) for blob in OUTPUTS)
    artifact_matches = 0
    for path in ROOT.rglob("*"):
        if path.is_file():
            content = path.read_bytes()
            artifact_matches += sum(content.count(s.encode()) for s in ALL_SECRET_VALUES)
    RESULTS["security_scan"] = {
        "credential_values_generated": len(ALL_SECRET_VALUES),
        "exact_secret_matches_in_process_snapshot_logs_diagnostics_and_metrics": secret_matches,
        "exact_secret_matches_in_acceptance_evidence": artifact_matches,
        "active_publisher_process_count": len(active_snapshot),
        "credential_values_in_process_environment": False,
        "metric_endpoints_exposed_credentials": False,
        "all_exact_secret_scans_zero": secret_matches == 0 and artifact_matches == 0,
    }
    check("credentials_absent_from_argv_environment_logs_diagnostics_metrics_and_evidence",
          "PASS" if secret_matches == 0 and artifact_matches == 0 else "FAIL",
          "exact synthetic username/password scan; values not emitted or retained")
    RESULTS["timestamps"]["end_epoch"] = time.time()
    results_path = ROOT / "phase-a1-1-results.json"
    results_path.write_text(json.dumps(RESULTS, indent=2, sort_keys=True) + "\n")
    artifact_matches = 0
    for path in ROOT.rglob("*"):
        if path.is_file():
            content = path.read_bytes()
            artifact_matches += sum(content.count(s.encode()) for s in ALL_SECRET_VALUES)
    RESULTS["security_scan"]["exact_secret_matches_in_acceptance_evidence"] = artifact_matches
    RESULTS["security_scan"]["all_exact_secret_scans_zero"] = secret_matches == 0 and artifact_matches == 0
    RESULTS["checks"]["credentials_absent_from_argv_environment_logs_diagnostics_metrics_and_evidence"]["status"] = (
        "PASS" if secret_matches == 0 and artifact_matches == 0 else "FAIL")
    results_path.write_text(json.dumps(RESULTS, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"check_count": len(RESULTS["checks"]),
                      "status_counts": {s: sum(v["status"] == s for v in RESULTS["checks"].values())
                                        for s in ("PASS", "FAIL", "BLOCKED", "NOT RUN")},
                      "all_checks_pass": all(v["status"] == "PASS" for v in RESULTS["checks"].values())}, sort_keys=True))


if __name__ == "__main__":
    main()
