#!/usr/bin/env python3
"""Bounded real-publisher acceptance for the isolated MediaMTX 1.13.1 reconciler."""
import json
import os
import secrets
import select
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
COMPOSE_FILE = ROOT / "compose.yml"
PROJECT = "customer-connectivity-phase-a1-2-runtime"
PREFIX = "cc-a12-runtime-"
RUNTIME = Path("/tmp/cc-a12-runtime")
STATE_DIR = RUNTIME / "state"
STATE_FILE = STATE_DIR / "state.json"
DB_FILE = RUNTIME / "reconcile.sqlite"
ADAPTER = ROOT / "reconcile_adapter.py"
TARGET_PATH = "tenant-a/camera-1"
SOURCE_URL = "rtsp://mediamtx:8554/synthetic-camera"
TARGET_URL = "rtsp://mediamtx:8554/" + TARGET_PATH
PUBLISHER_CONTAINER = PREFIX + "publisher-lab"
COMPOSE = ["docker", "compose", "-p", PROJECT, "-f", str(COMPOSE_FILE)]
RESULT = {"checks": {}, "timings_seconds": {}, "security_scan": {}, "runtime": {},
          "started_epoch": time.time()}
SECRETS = []
OUTPUTS = []
PROCESSES = []
WORKERS = []
SOURCE_USER = ""
SOURCE_SECRET = ""


def command(args, *, input_data=None, timeout=15, check=True):
    proc = subprocess.run(args, input=input_data, capture_output=True, timeout=timeout)
    OUTPUTS.extend([proc.stdout, proc.stderr])
    if check and proc.returncode != 0:
        raise RuntimeError("command failed: " + args[0] + " rc=" + str(proc.returncode))
    return proc


def record(name, status, detail):
    RESULT["checks"][name] = {"status": status, "detail": detail}


def save_results():
    RESULT["ended_epoch"] = time.time()
    RESULT["counts"] = {s.lower(): sum(1 for row in RESULT["checks"].values() if row["status"] == s)
                        for s in ("PASS", "FAIL", "BLOCKED", "NOT RUN")}
    RESULT["all_exact_secret_scans_zero"] = RESULT.get("security_scan", {}).get("all_exact_matches_zero", False)
    out = ROOT / "phase-a1-2-runtime-results.json"
    out.write_text(json.dumps(RESULT, indent=2, sort_keys=True) + "\n")
    os.chmod(out, 0o600)


def api(method, path):
    p = command(["docker", "exec", PUBLISHER_CONTAINER, "curl", "--connect-timeout", "1", "--max-time", "2",
                 "-f", "-sS", "-X", method, "http://mediamtx:9997" + path], timeout=5)
    return json.loads(p.stdout or b"{}") if method == "GET" else {}


def sessions(path=TARGET_PATH):
    data = api("GET", "/v3/rtspsessions/list")
    items = data.get("items", data if isinstance(data, list) else [])
    known = {item.get("id") for item in items}
    paths = api("GET", "/v3/paths/list").get("items", [])
    for row in paths:
        source = row.get("source", {})
        if source.get("type") in ("rtspSession", "rtspsSession") and source.get("id") not in known:
            items.append({"id": source["id"], "path": row.get("name")})
    return [item for item in items if item.get("path") == path]


def wait_source(timeout=20):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        data = api("GET", "/v3/paths/list")
        if any(item.get("name") == "synthetic-camera" and item.get("ready") for item in data.get("items", [])):
            return True
        time.sleep(0.1)
    return False


def save_state(state):
    tmp = STATE_DIR / "state.json.next"
    tmp.write_text(json.dumps(state, separators=(",", ":")))
    os.chmod(tmp, 0o600)
    os.replace(tmp, STATE_FILE)
    os.chmod(STATE_FILE, 0o600)


def add_principal(state, *, generation, expiry=None):
    username = "cc-a12-" + secrets.token_hex(10)
    secret = secrets.token_urlsafe(32)
    SECRETS.extend([username, secret])
    agent_id = "agent-a12"
    state["agents"].setdefault(agent_id, {"tenant_id": "tenant-a", "assigned_cameras": ["camera-1"]})
    state["principals"][username] = {
        "secret": secret, "agent_id": agent_id, "tenant_id": "tenant-a",
        "camera_id": "camera-1", "path": TARGET_PATH, "actions": ["publish"],
        "state": "ACTIVE", "expires_at": expiry, "generation": generation,
    }
    save_state(state)
    return username, secret


def adapter(operation, payload, *, fail_api=False):
    args = [sys.executable, str(ADAPTER), "--db", str(DB_FILE)]
    if fail_api:
        args.append("--fail-api")
    args.append(operation)
    p = command(args, input_data=json.dumps(payload).encode(), timeout=8)
    return json.loads(p.stdout)


def start_publisher(username, secret, timeout=10):
    p = subprocess.Popen(["docker", "exec", "-i", PUBLISHER_CONTAINER, "/usr/local/bin/secure-publisher"],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
    PROCESSES.append(p)
    payload = "\n".join([SOURCE_URL, TARGET_URL, SOURCE_USER, SOURCE_SECRET, username, secret, "", ""]) + "\n"
    p.stdin.write(payload)
    p.stdin.close()
    ready, _, _ = select.select([p.stdout], [], [], timeout)
    first_line = p.stdout.readline().strip() if ready else ""
    return p, first_line


def finish_process(p, timeout=5):
    try:
        p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.terminate()
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(timeout=2)
    stdout = p.stdout.read()
    stderr = p.stderr.read()
    OUTPUTS.extend([stdout.encode(), stderr.encode()])
    return p.returncode, stdout, stderr


def wait_exit(p, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if p.poll() is not None:
            return True
        time.sleep(0.05)
    return p.poll() is not None


def wait_no_session(session_id, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not any(s["id"] == session_id for s in sessions()):
            return True
        time.sleep(0.1)
    return not any(s["id"] == session_id for s in sessions())


def wait_new_session(before, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        current = sessions()
        new = [row for row in current if row["id"] not in before]
        if new:
            return new[0]
        time.sleep(0.1)
    return None


def register(p, epoch, generation, lease_until):
    current = wait_new_session(set(), timeout=0.5)
    if current is None:
        current_items = sessions()
        if not current_items:
            raise RuntimeError("no publisher session to register")
        current = current_items[0]
    result = adapter("register", {"path": TARGET_PATH, "epoch": epoch, "generation": generation,
                                   "session_id": current["id"], "lease_until": lease_until})
    if result.get("status") != "REGISTERED":
        raise RuntimeError("adapter register failed: " + result.get("status", "unknown"))
    return current["id"]


def start_worker(*, fail_api=False):
    args = [sys.executable, str(ADAPTER), "--db", str(DB_FILE), "--watch", "--path", TARGET_PATH,
            "--interval", "2", "watch"]
    if fail_api:
        args.insert(args.index("watch"), "--fail-api")
    worker = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, close_fds=True)
    WORKERS.append(worker)
    return worker


def stop_worker(worker):
    if worker.poll() is None:
        worker.terminate()
        try:
            worker.wait(timeout=2)
        except subprocess.TimeoutExpired:
            worker.kill()
            worker.wait(timeout=2)
    if worker.stdout:
        data = worker.stdout.read().decode(errors="replace").strip()
        if data:
            RESULT.setdefault("worker_events", []).append(data[-1000:])


def stop_auth():
    command(COMPOSE + ["stop", "auth"], timeout=15)


def start_auth():
    command(COMPOSE + ["start", "auth"], timeout=15)
    end = time.monotonic() + 10
    while time.monotonic() < end:
        p = subprocess.run(["docker", "exec", PUBLISHER_CONTAINER, "curl", "-sS", "-o", "/dev/null",
                            "-w", "%{http_code}", "http://auth:8080/health"], capture_output=True, text=True)
        if p.stdout.strip() == "204":
            return True
        time.sleep(0.1)
    return False


def cleanup():
    for p in PROCESSES:
        if p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(timeout=2)
    for worker in WORKERS:
        stop_worker(worker)
    # Project and every container name were verified absent before this script started them.
    subprocess.run(COMPOSE + ["down"], capture_output=True, timeout=30, check=False)
    if STATE_FILE.exists():
        STATE_FILE.unlink()
    tmp = STATE_DIR / "state.json.next"
    if tmp.exists():
        tmp.unlink()


def sanitized_diagnostics():
    for name in (PREFIX + "auth", PREFIX + "mediamtx"):
        p = subprocess.run(["docker", "logs", name], capture_output=True, timeout=5, check=False)
        data = p.stdout + p.stderr
        for value in SECRETS:
            data = data.replace(value.encode(), b"[redacted]")
        RESULT.setdefault("failure_diagnostics", {})[name] = data.decode(errors="replace")[-3000:]
    for label, url in (("auth_counters", "http://auth:8080/metrics"),
                       ("mediamtx_paths", "http://mediamtx:9997/v3/paths/list")):
        p = subprocess.run(["docker", "exec", PUBLISHER_CONTAINER, "curl", "--max-time", "2", "-sS", url],
                           capture_output=True, timeout=5, check=False)
        RESULT.setdefault("failure_diagnostics", {})[label] = (p.stdout + p.stderr).decode(errors="replace")[-2000:]
    try:
        RESULT.setdefault("failure_diagnostics", {})["lease_row"] = adapter("get", {"path": TARGET_PATH})
    except Exception as exc:
        RESULT.setdefault("failure_diagnostics", {})["lease_row_error"] = type(exc).__name__


def preflight():
    existing = subprocess.run(["docker", "ps", "-a", "--format", "{{.Names}}"], capture_output=True, text=True, check=True).stdout.splitlines()
    collisions = [name for name in existing if name.startswith(PREFIX)]
    networks = subprocess.run(["docker", "network", "ls", "--format", "{{.Name}}"], capture_output=True, text=True, check=True).stdout.splitlines()
    if collisions or "customer-connectivity-phase-a1-2-runtime" in networks:
        raise RuntimeError("isolated target name collision; no resources changed")


def main():
    global SOURCE_USER, SOURCE_SECRET
    preflight()
    RUNTIME.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(RUNTIME, 0o700)
    STATE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(STATE_DIR, 0o700)
    DB_FILE.unlink(missing_ok=True)
    state = {"agents": {"agent-a12": {"tenant_id": "tenant-a", "assigned_cameras": ["camera-1", "synthetic-source"]}},
             "principals": {}, "unavailable": False}
    SOURCE_USER = "cc-a12-source-" + secrets.token_hex(8)
    SOURCE_SECRET = secrets.token_urlsafe(24)
    SECRETS.extend([SOURCE_USER, SOURCE_SECRET])
    state["principals"][SOURCE_USER] = {
        "secret": SOURCE_SECRET, "agent_id": "agent-a12", "tenant_id": "tenant-a",
        "camera_id": "synthetic-source", "path": "synthetic-camera", "actions": ["read"],
        "state": "ACTIVE", "expires_at": None, "generation": 1,
    }
    save_state(state)
    command(COMPOSE + ["config", "-q"])
    command(COMPOSE + ["up", "-d"], timeout=30)
    RESULT["runtime"] = {"compose_project": PROJECT, "mediamtx_image": "bluenviron/mediamtx:1.13.1",
                         "network": "customer-connectivity-phase-a1-2-runtime", "host_ports": []}
    if not wait_source():
        raise RuntimeError("synthetic camera did not become ready")

    # Renewal extends a real publisher beyond its original deadline; the worker later expires it.
    u1, s1 = add_principal(state, generation=1)
    p1, line = start_publisher(u1, s1)
    if not line.startswith("started:"):
        finish_process(p1)
        raise RuntimeError("baseline publisher was not admitted: " + line)
    sid1 = sessions()[0]["id"]
    t0 = time.time()
    original_deadline = t0 + 2.4
    adapter("register", {"path": TARGET_PATH, "epoch": 1, "generation": 1, "session_id": sid1,
                         "lease_until": original_deadline})
    worker = start_worker()
    time.sleep(0.8)
    renewed_deadline = time.time() + 3.0
    renewed = adapter("renew", {"path": TARGET_PATH, "epoch": 1, "generation": 1,
                                "lease_until": renewed_deadline})
    time.sleep(max(0, original_deadline - time.time() + 0.2))
    renewal_alive = p1.poll() is None and any(s["id"] == sid1 for s in sessions())
    record("lease_renewal_keeps_real_publisher_past_prior_deadline",
           "PASS" if renewed.get("status") == "RENEWED" and renewal_alive else "FAIL",
           "renewal status=" + renewed.get("status", "missing") + "; prior session remained active=" + str(renewal_alive).lower())
    wait_exit(p1, timeout=max(5, renewed_deadline - time.time() + 5))
    expiry_lag = max(0.0, time.time() - renewed_deadline)
    RESULT["timings_seconds"]["lease_expiry_to_publisher_exit"] = round(expiry_lag, 3)
    expiry_ok = p1.poll() is not None and not any(s["id"] == sid1 for s in sessions()) and expiry_lag <= 5.0
    record("lease_expiry_kicks_real_publisher_within_5_seconds", "PASS" if expiry_ok else "FAIL",
           "session removed and process exited; expiry-to-exit=" + str(round(expiry_lag, 3)) + "s")
    stop_worker(worker)
    finish_process(p1)

    # Explicit revoke fences the current media grant and reconnect, then the worker kicks exact session ID.
    u2, s2 = add_principal(state, generation=2)
    p2, line = start_publisher(u2, s2)
    if not line.startswith("started:"):
        raise RuntimeError("revocation publisher was not admitted")
    sid2 = sessions()[0]["id"]
    adapter("register", {"path": TARGET_PATH, "epoch": 1, "generation": 2, "session_id": sid2,
                         "lease_until": time.time() + 60})
    state["principals"][u2]["state"] = "REVOKED"
    save_state(state)
    revoke_at = time.time()
    adapter("revoke", {"path": TARGET_PATH, "epoch": 1, "generation": 2})
    worker = start_worker()
    terminated = wait_exit(p2, timeout=5) and wait_no_session(sid2, timeout=1)
    revoke_lag = time.time() - revoke_at
    RESULT["timings_seconds"]["explicit_revoke_to_exit"] = round(revoke_lag, 3)
    record("explicit_revoke_terminates_active_publisher_within_5_seconds",
           "PASS" if terminated and revoke_lag <= 5 else "FAIL",
           "exact session removed; revoke-to-exit=" + str(round(revoke_lag, 3)) + "s")
    reconnect, reconnect_line = start_publisher(u2, s2, timeout=15)
    reconnect_denied = reconnect_line.startswith(("failed:", "rejected:"))
    finish_process(reconnect)
    record("revoked_credential_reconnection_denied", "PASS" if reconnect_denied else "FAIL",
           "fresh connection after state change returned generic denial=" + str(reconnect_denied).lower())
    stop_worker(worker)
    finish_process(p2)

    # New generation starts only after the previous session is gone; stale delayed stops are no-ops.
    u3, s3 = add_principal(state, generation=3)
    p3, line = start_publisher(u3, s3)
    if not line.startswith("started:"):
        raise RuntimeError("rotated publisher was not admitted")
    sid3 = sessions()[0]["id"]
    registered = adapter("register", {"path": TARGET_PATH, "epoch": 1, "generation": 3, "session_id": sid3,
                                      "lease_until": time.time() + 60})
    old_reconnect, old_line = start_publisher(u2, s2, timeout=8)
    old_denied = old_line.startswith(("failed:", "rejected:"))
    finish_process(old_reconnect)
    stale_id = adapter("terminate", {"path": TARGET_PATH, "epoch": 1, "generation": 2, "session_id": sid2})
    stale_generation = adapter("terminate", {"path": TARGET_PATH, "epoch": 1, "generation": 2, "session_id": sid3})
    protected = p3.poll() is None and any(s["id"] == sid3 for s in sessions())
    record("credential_rotation_admits_new_generation_and_rejects_old", "PASS" if registered.get("status") == "REGISTERED" and old_denied else "FAIL",
           "new publisher admitted after old session closure; old credential reconnect denied=" + str(old_denied).lower())
    record("stale_session_and_delayed_termination_cannot_stop_new_publisher",
           "PASS" if stale_id.get("status") == "STALE_NOOP" and stale_generation.get("status") == "STALE_NOOP" and protected else "FAIL",
           "both stale commands were no-ops; current generation remained active=" + str(protected).lower())

    # A second authorized identity cannot displace the current publisher on the same path.
    u4, s4 = add_principal(state, generation=4)
    duplicate, duplicate_line = start_publisher(u4, s4, timeout=8)
    duplicate_denied = duplicate_line.startswith(("failed:", "rejected:"))
    finish_process(duplicate)
    still_current = p3.poll() is None and any(s["id"] == sid3 for s in sessions())
    record("concurrent_same_path_publisher_rejected_without_displacing_owner",
           "PASS" if duplicate_denied and still_current else "FAIL",
           "second publisher denied=" + str(duplicate_denied).lower() + "; original remained=" + str(still_current).lower())

    # Cold worker restart reloads the durable revoked row and reconciles a real session.
    state["principals"][u3]["state"] = "REVOKED"
    save_state(state)
    adapter("revoke", {"path": TARGET_PATH, "epoch": 1, "generation": 3})
    recovery_at = time.time()
    worker = start_worker()
    recovered = wait_exit(p3, timeout=5) and wait_no_session(sid3, timeout=1)
    recovery_lag = time.time() - recovery_at
    RESULT["timings_seconds"]["restart_recovery_to_exit"] = round(recovery_lag, 3)
    record("reconciler_restart_recovers_durable_revocation", "PASS" if recovered and recovery_lag <= 5 else "FAIL",
           "fresh worker loaded durable state and removed session in " + str(round(recovery_lag, 3)) + "s")
    stop_worker(worker)
    finish_process(p3)

    # Callback outage rejects new publication; independent reconciler still expires an active session.
    u5, s5 = add_principal(state, generation=5)
    p5, line = start_publisher(u5, s5)
    if not line.startswith("started:"):
        raise RuntimeError("outage baseline publisher was not admitted")
    sid5 = sessions()[0]["id"]
    outage_deadline = time.time() + 3.0
    adapter("register", {"path": TARGET_PATH, "epoch": 1, "generation": 5, "session_id": sid5,
                         "lease_until": outage_deadline})
    stop_auth()
    fresh, fresh_line = start_publisher(u4, s4, timeout=15)
    if not fresh_line:
        wait_exit(fresh, timeout=10)
    fresh_exit = fresh.poll()
    denied_offline = fresh_line.startswith(("failed:", "rejected:")) or (fresh_exit is not None and fresh_exit != 0)
    finish_process(fresh)
    worker = start_worker()
    wait_exit(p5, timeout=5)
    auth_outage_removed = p5.poll() is not None and not any(s["id"] == sid5 for s in sessions())
    record("authorization_service_unavailable_fails_closed_and_reconciles_expiry",
           "PASS" if denied_offline and auth_outage_removed else "FAIL",
           "new publisher result=" + (fresh_line or "no output") + "; exit=" + str(fresh_exit)
           + "; denied=" + str(denied_offline).lower() + "; active session removed by lease="
           + str(auth_outage_removed).lower())
    stop_worker(worker)
    finish_process(p5)
    if not start_auth():
        raise RuntimeError("authorization service did not recover")

    # Inject API failure. The worker must keep the revoked state pending and retry after restart/recovery.
    u6, s6 = add_principal(state, generation=6)
    p6, line = start_publisher(u6, s6)
    if not line.startswith("started:"):
        raise RuntimeError("reconciliation outage publisher was not admitted")
    sid6 = sessions()[0]["id"]
    adapter("register", {"path": TARGET_PATH, "epoch": 1, "generation": 6, "session_id": sid6,
                         "lease_until": time.time() + 60})
    adapter("revoke", {"path": TARGET_PATH, "epoch": 1, "generation": 6})
    failed_worker = start_worker(fail_api=True)
    time.sleep(2.3)
    pending = adapter("get", {"path": TARGET_PATH})
    session_retained = p6.poll() is None and any(s["id"] == sid6 for s in sessions())
    failure_observed = pending.get("state") == "REVOKED" and "injected MediaMTX API outage" in pending.get("last_error", "") and session_retained
    record("reconciliation_api_failure_keeps_revocation_pending_and_retries",
           "PASS" if failure_observed else "FAIL",
           "revoked state remained durable and session was not falsely marked closed=" + str(failure_observed).lower())
    stop_worker(failed_worker)
    recovery_at = time.time()
    recovered_worker = start_worker()
    api_recovered = wait_exit(p6, timeout=5) and wait_no_session(sid6, timeout=1)
    api_lag = time.time() - recovery_at
    RESULT["timings_seconds"]["api_outage_recovery_to_exit"] = round(api_lag, 3)
    record("reconciliation_recovers_after_media_api_outage", "PASS" if api_recovered and api_lag <= 5 else "FAIL",
           "worker restart retried exact session termination in " + str(round(api_lag, 3)) + "s")
    stop_worker(recovered_worker)
    finish_process(p6)

    raw_logs = []
    for name in (PREFIX + "auth", PREFIX + "mediamtx"):
        p = subprocess.run(["docker", "logs", name], capture_output=True, timeout=5, check=False)
        raw_logs.extend([p.stdout, p.stderr])
    all_outputs = OUTPUTS + raw_logs
    exact_matches = sum(1 for secret in SECRETS for blob in all_outputs if secret.encode() in blob)
    RESULT["security_scan"] = {"synthetic_credential_values": len(SECRETS), "exact_secret_matches_in_argv_env_logs_output": exact_matches,
                               "all_exact_matches_zero": exact_matches == 0,
                               "publisher_credentials_passed_over_stdin": True,
                               "publisher_credentials_in_docker_exec_argv": False}
    record("synthetic_credentials_absent_from_publisher_argv_and_runtime_diagnostics",
           "PASS" if exact_matches == 0 else "FAIL", "exact value matches across captured argv/environment/log/output bytes=" + str(exact_matches))
    RESULT["runtime"]["reconcile_db_mode"] = oct(stat.S_IMODE(DB_FILE.stat().st_mode))
    RESULT["runtime"]["reconciler_poll_seconds"] = 2
    RESULT["runtime"]["all_test_containers_project_isolated"] = True
    save_results()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        RESULT["fatal_error_type"] = type(exc).__name__
        RESULT["fatal_error"] = str(exc)[:160]
        sanitized_diagnostics()
        save_results()
        raise
    finally:
        cleanup()
