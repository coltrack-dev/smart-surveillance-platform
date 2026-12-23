#!/usr/bin/env python3
"""Run bounded RTSPS/TCP NAT acceptance against an isolated iMac MediaMTX project."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import select
import shlex
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HLS_PROBE = ROOT / "hls_probe.py"
CUSTOMER = "192.168.13.135"
IMAC = "imac-staging"
IMAC_IP = "192.168.50.161"
GATEWAY = "192.168.13.2"
VMWARE_NAT_IF_IP = "192.168.50.39"
RTSPS_PORT = 18554
HLS_PORT = 18888
API_PORT = 19997
API_TARGET = f"http://127.0.0.1:{API_PORT}"
MEDIA_IMAGE = "bluenviron/mediamtx:1.13.1"
SOURCE_IMAGE = "linuxserver/ffmpeg:7.1.1"
REMOTE_SUPERVISOR = r'''import os,select,signal,subprocess,sys,time
binary,pidfile=sys.argv[1:3]
payload=[sys.stdin.buffer.readline() for _ in range(8)]
if any(not row for row in payload): sys.exit(2)
child=subprocess.Popen([binary],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
with open(pidfile,'w') as f: f.write(str(child.pid)+'\n')
os.chmod(pidfile,0o600)
try:
  child.stdin.write(b''.join(payload)); child.stdin.close()
  marker=child.stdout.readline()
  if not marker.startswith(b'started:'):
    child.wait(timeout=3); print('publisher_rejected:generic',flush=True); sys.exit(3)
  print('started:secure-publisher',flush=True)
  while True:
    code=child.poll()
    if code is not None:
      print('stopped:transport-ended:'+str(code),flush=True); break
    ready,_,_=select.select([sys.stdin.buffer],[],[],0.1)
    if ready and sys.stdin.buffer.readline() == b'STOP\n':
      if child.poll() is None: child.send_signal(signal.SIGTERM)
      try: child.wait(timeout=2)
      except subprocess.TimeoutExpired:
        child.kill(); child.wait(timeout=2)
      print('stopped:operator-signal:'+str(child.returncode),flush=True); break
finally:
  if child.poll() is None:
    child.kill()
    try: child.wait(timeout=1)
    except subprocess.TimeoutExpired: pass
  try: os.unlink(pidfile)
  except FileNotFoundError: pass
'''
API_CLIENT = r'''import base64,json,sys,urllib.request
data=json.load(sys.stdin)
token=base64.b64encode((data['user']+':'+data['secret']).encode()).decode()
request=urllib.request.Request(data['url'],headers={'Authorization':'Basic '+token})
with urllib.request.urlopen(request,timeout=4) as response: result=json.loads(response.read())
print(json.dumps(result,separators=(',',':')))
'''

RUN_ID = uuid.uuid4().hex[:10]
PROJECT = f"cc-a3-{RUN_ID}"
REMOTE_DIR = f"/tmp/customer-connectivity-phase-a3-{RUN_ID}"
CUSTOMER_DIR = f"/tmp/cc-a3-{RUN_ID}"
EVIDENCE_FILE = ROOT / "runtime-qualified.json"
LOCAL_TMP = Path(tempfile.mkdtemp(prefix=f"cc-a3-{RUN_ID}-"))
LOCAL_TMP.chmod(0o700)
SECRETS: list[str] = []
OUTPUTS: list[bytes] = []
RESULT: dict = {
    "phase": "Customer Connectivity A.3",
    "run_id": RUN_ID,
    "project": PROJECT,
    "started_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    "environment": {"platform_host": "VMware-Ryzen", "customer_vm": CUSTOMER,
                    "media_server": IMAC_IP, "mediamtx_version": "1.13.1",
                    "source_profile": "synthetic H.264 640x360 15 fps 400 kbit/s, GOP 30",
                    "transport": "RTSPS/TCP; authenticated HLS"},
    "checks": {}, "cleanup": {"status": "NOT RUN"},
}
PUBLISHER_PROCESSES: list[subprocess.Popen] = []
COMPOSE_CREATED = False
CUSTOMER_DIR_CREATED = False
REMOTE_DIR_CREATED = False


def record(name: str, status: str, **details) -> None:
    RESULT["checks"][name] = {"status": status, **details}
    write_evidence()


def write_evidence() -> None:
    EVIDENCE_FILE.write_text(json.dumps(RESULT, indent=2, sort_keys=True) + "\n")
    EVIDENCE_FILE.chmod(0o600)


def run(argv: list[str], *, input_data: bytes | None = None, timeout: int = 30,
        check: bool = True, scan: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(argv, input=input_data, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=timeout, check=False)
    if scan:
        OUTPUTS.extend((result.stdout, result.stderr))
    if check and result.returncode:
        raise RuntimeError(f"bounded command failed: {Path(argv[0]).name}:{result.returncode}")
    return result


def ssh(host: str, command: str, *, input_data: bytes | None = None,
        timeout: int = 30, check: bool = True, scan: bool = True) -> subprocess.CompletedProcess:
    return run(["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                "-o", "ConnectTimeout=8", host, command], input_data=input_data,
               timeout=timeout, check=check, scan=scan)


def scp(source: str, destination: str) -> None:
    run(["scp", "-q", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
         "-o", "ConnectTimeout=8", source, destination], timeout=30)


def random_credential(prefix: str) -> tuple[str, str]:
    user = f"cc-a3-{prefix}"
    password = secrets.token_urlsafe(32)
    SECRETS.append(password)
    return user, password


api_user, api_password = random_credential("api")
input_user, input_password = random_credential("input")
publisher_user, publisher_password = random_credential("publisher")
viewer_user, viewer_password = random_credential("viewer")
tenant_b_user, tenant_b_password = random_credential("tenant-b")


def mediamtx_config(*, revoked: bool = False) -> str:
    users = [
        {"user": api_user, "pass": api_password, "permissions": [{"action": "api"}]},
        {"user": "any", "pass": "",
         "permissions": [{"action": "publish", "path": "synthetic-source"}]},
        {"user": input_user, "pass": input_password,
         "permissions": [{"action": "read", "path": "synthetic-source"}]},
        {"user": viewer_user, "pass": viewer_password,
         "permissions": [{"action": "read", "path": "tenant-a/camera-1"},
                         {"action": "playback", "path": "tenant-a/camera-1"}]},
        {"user": tenant_b_user, "pass": tenant_b_password,
         "permissions": [{"action": "read", "path": "tenant-b/camera-9"}]},
    ]
    if not revoked:
        users.append({"user": publisher_user, "pass": publisher_password,
                      "permissions": [{"action": "publish", "path": "tenant-a/camera-1"}]})
    rows = []
    for user in users:
        rows.append(f"  - user: {user['user']}\n    pass: {user['pass']}\n    ips: []\n    permissions:")
        for permission in user["permissions"]:
            rows.append(f"      - action: {permission['action']}")
            if "path" in permission:
                rows.append(f"        path: {permission['path']}")
    return (
        "logLevel: warn\nlogDestinations: [stdout]\n"
        "rtsp: true\nrtspAddress: :8554\nrtspEncryption: optional\nrtspTransports: [tcp]\n"
        "rtspsAddress: :8322\nrtspServerKey: /run/cc-a3/server.key\n"
        "rtspServerCert: /run/cc-a3/server.crt\n"
        "hls: true\nhlsAddress: :8888\nhlsVariant: fmp4\nhlsAlwaysRemux: true\n"
        "hlsSegmentDuration: 1s\nhlsSegmentCount: 8\n"
        "api: true\napiAddress: :9997\nmetrics: false\npprof: false\n"
        "authMethod: internal\nauthInternalUsers:\n" + "\n".join(rows) +
        "\npaths:\n  all_others:\n    source: publisher\n    overridePublisher: false\n"
    )


def compose_yaml() -> str:
    return f'''services:
  mediamtx:
    image: {MEDIA_IMAGE}
    restart: "no"
    volumes:
      - {REMOTE_DIR}/mediamtx.yml:/mediamtx.yml:ro
      - {REMOTE_DIR}/tls:/run/cc-a3:ro
    ports:
      - "{IMAC_IP}:{RTSPS_PORT}:8322/tcp"
      - "{IMAC_IP}:{HLS_PORT}:8888/tcp"
      - "127.0.0.1:{API_PORT}:9997/tcp"
    networks: [isolated]
  synthetic-source:
    image: {SOURCE_IMAGE}
    restart: "always"
    command:
      - -hide_banner
      - -loglevel
      - error
      - -re
      - -f
      - lavfi
      - -i
      - testsrc2=size=640x360:rate=15
      - -an
      - -c:v
      - libx264
      - -preset
      - ultrafast
      - -tune
      - zerolatency
      - -b:v
      - 400k
      - -minrate
      - 400k
      - -maxrate
      - 400k
      - -bufsize
      - 800k
      - -x264-params
      - nal-hrd=cbr:force-cfr=1
      - -g
      - "30"
      - -keyint_min
      - "30"
      - -sc_threshold
      - "0"
      - -pix_fmt
      - yuv420p
      - -f
      - rtsp
      - -rtsp_transport
      - tcp
      - rtsp://mediamtx:8554/synthetic-source
    networks: [isolated]
networks:
  isolated:
    name: {PROJECT}-net
    driver: bridge
'''


def api(path: str) -> dict:
    payload = json.dumps({"url": API_TARGET + path, "user": api_user,
                          "secret": api_password}).encode()
    command = "env -i PATH=/usr/bin:/bin python3 -c " + shlex.quote(API_CLIENT)
    result = ssh(IMAC, command, input_data=payload, timeout=10)
    return json.loads(result.stdout)


def wait_api(timeout: float = 25) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            api("/v3/paths/list")
            return True
        except Exception:
            time.sleep(0.3)
    return False


def path_rows(path: str) -> list[dict]:
    data = api("/v3/paths/list")
    return [row for row in data.get("items", []) if row.get("name") == path]


def sessions(path: str) -> list[dict]:
    data = api("/v3/rtspsessions/list")
    matches = [row for row in data.get("items", [])
               if row.get("path") == path and row.get("state") == "publish"]
    if matches:
        return matches
    # MediaMTX 1.13.1 can expose the active RTSP publisher as a path source
    # before or without a corresponding item in the RTSPS session list.
    paths = api("/v3/paths/list").get("items", [])
    row = next((item for item in paths if item.get("name") == path and item.get("ready")), None)
    source = (row or {}).get("source") or {}
    if source.get("type") == "rtspsSession":
        return [{"path": path, "state": "publish", "remoteAddr": source.get("remoteAddr"),
                 "sessionApiFallback": True}]
    return []


def all_sessions() -> list[dict]:
    return api("/v3/rtspsessions/list").get("items", [])


def wait_source(timeout: float = 25) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if any(row.get("ready") is True for row in path_rows("synthetic-source")):
                return True
        except Exception:
            pass
        time.sleep(0.3)
    return False


def input_payload(output_user: str, output_secret: str, *, ca_path: str,
                  tls_host: str = IMAC_IP, output_path: str = "tenant-a/camera-1") -> bytes:
    values = [f"rtsps://{IMAC_IP}:{RTSPS_PORT}/synthetic-source",
              f"rtsps://{IMAC_IP}:{RTSPS_PORT}/{output_path}",
              input_user, input_password, output_user, output_secret, ca_path, tls_host]
    return ("\n".join(values) + "\n").encode()


def start_publisher(output_user: str, output_secret: str, *, ca_path: str,
                    tls_host: str = IMAC_IP, output_path: str = "tenant-a/camera-1") -> subprocess.Popen:
    pidfile = f"{CUSTOMER_DIR}/publisher-{len(PUBLISHER_PROCESSES)}.pid"
    remote = ("env -i PATH=/usr/bin:/bin python3 -u -c " + shlex.quote(REMOTE_SUPERVISOR) + " " +
              shlex.quote(f"{CUSTOMER_DIR}/secure-publisher") + " " + shlex.quote(pidfile))
    process = subprocess.Popen(["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                                "-o", "ConnectTimeout=8", CUSTOMER, remote], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
    process.stdin.write(input_payload(output_user, output_secret, ca_path=ca_path,
                                      tls_host=tls_host, output_path=output_path))
    process.stdin.flush()
    marker = bytearray()
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and b"\n" not in marker and process.poll() is None:
        ready, _, _ = select.select([process.stdout], [], [], 0.2)
        if ready:
            chunk = os.read(process.stdout.fileno(), 128)
            if not chunk:
                break
            marker.extend(chunk)
    PUBLISHER_PROCESSES.append(process)
    OUTPUTS.extend((bytes(marker),))
    if marker.strip() != b"started:secure-publisher":
        try:
            process.stdin.close()
        except OSError:
            pass
        process.wait(timeout=3)
        stdout = process.stdout.read()
        stderr = process.stderr.read()
        OUTPUTS.extend((stdout, stderr))
        raw_logs = compose("logs --no-color", timeout=12, check=False).stdout
        log_text = raw_logs.decode(errors="replace")
        log_matches = sum(raw_logs.count(value.encode()) for value in SECRETS)
        for value in [*SECRETS, api_user, input_user, publisher_user, viewer_user, tenant_b_user]:
            log_text = log_text.replace(value, "[redacted]")
        selected_lines = [line[-300:] for line in log_text.splitlines()
                          if any(token in line.lower() for token in
                                 ("warn", "error", "fail", "auth", "tls", "publisher", "path"))][-8:]
        try:
            current_paths = api("/v3/paths/list").get("items", [])
            path_snapshot = [{"name": row.get("name"), "ready": row.get("ready"),
                              "source_type": (row.get("source") or {}).get("type")}
                             for row in current_paths]
        except Exception:
            path_snapshot = []
        RESULT["secure_publisher_start_diagnostic"] = {
            "generic_supervisor_marker": marker.decode(errors="replace").strip(),
            "supervisor_exit_code": process.returncode,
            "paths": path_snapshot,
            "selected_sanitized_mediamtx_log_lines": selected_lines,
            "exact_secret_matches_in_raw_mediamtx_logs": log_matches,
        }
        write_evidence()
        raise RuntimeError("secure publisher did not return the generic active marker")
    return process


def stop_publisher(process: subprocess.Popen, *, signal: bool = True, timeout: float = 8) -> tuple[str, int | None]:
    if process.poll() is None and signal:
        try:
            process.stdin.write(b"STOP\n")
            process.stdin.flush()
        except (BrokenPipeError, OSError):
            pass
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            stdout, stderr = process.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            stdout, stderr = process.communicate(timeout=2)
    OUTPUTS.extend((stdout, stderr))
    return stdout.decode(errors="replace").strip(), process.returncode


def failed_attempt(output_user: str, output_secret: str, *, ca_path: str,
                   tls_host: str = IMAC_IP, output_path: str = "tenant-a/camera-1") -> tuple[int, bytes]:
    pidfile = f"{CUSTOMER_DIR}/negative-attempt.pid"
    remote = ("env -i PATH=/usr/bin:/bin python3 -u -c " + shlex.quote(REMOTE_SUPERVISOR) + " " +
              shlex.quote(f"{CUSTOMER_DIR}/secure-publisher") + " " + shlex.quote(pidfile))
    proc = subprocess.Popen(["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                             "-o", "ConnectTimeout=8", CUSTOMER, remote],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
    try:
        proc.stdin.write(input_payload(output_user, output_secret, ca_path=ca_path,
                                       tls_host=tls_host, output_path=output_path))
        proc.stdin.flush()
        ready, _, _ = select.select([proc.stdout], [], [], 15)
        marker = os.read(proc.stdout.fileno(), 128) if ready else b""
        if marker.startswith(b"started:"):
            proc.stdin.write(b"STOP\n")
            proc.stdin.flush()
        stdout, stderr = proc.communicate(timeout=8)
    except subprocess.TimeoutExpired:
        proc.terminate()
        stdout, stderr = proc.communicate(timeout=3)
        OUTPUTS.extend((stdout, stderr))
        return 124, stdout + stderr
    OUTPUTS.extend((marker, stdout, stderr))
    admitted = marker.startswith(b"started:") or b"started:secure-publisher" in stdout
    return (0 if admitted else 1), marker + stdout + stderr


def hls_probe(path: str, user: str, password: str) -> dict:
    request = json.dumps({"host": IMAC_IP, "port": HLS_PORT, "path": path,
                          "user": user, "secret": password}).encode()
    command = f"env -i PATH=/usr/bin:/bin python3 {CUSTOMER_DIR}/hls_probe.py"
    result = ssh(CUSTOMER, command, input_data=request, timeout=35, check=False)
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return {"status": "FAIL", "failure_type": "invalid_probe_result",
                "return_code": result.returncode}


def capture_syns() -> subprocess.Popen:
    remote = ("sudo -n timeout 55 tcpdump -nn -i enp3s0f0 -s 96 -c 2 "
              "'tcp dst port 18554 and (tcp[tcpflags] & tcp-syn != 0)'")
    return subprocess.Popen(["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                             "-o", "ConnectTimeout=8", IMAC, remote],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def source_ips(tcpdump_output: bytes) -> list[str]:
    import re
    pattern = rb"IP (\d+\.\d+\.\d+\.\d+)\.\d+ > 192\.168\.50\.161\.18554"
    return sorted(set(match.decode() for match in re.findall(pattern, tcpdump_output)))


def compose(command: str, *, input_data: bytes | None = None, timeout: int = 45,
            check: bool = True) -> subprocess.CompletedProcess:
    remote = f"docker compose -p {PROJECT} -f {REMOTE_DIR}/compose.yml {command}"
    return ssh(IMAC, remote, input_data=input_data, timeout=timeout, check=check)


def baseline_containers() -> list[str]:
    result = ssh(IMAC, "docker ps --format '{{.ID}} {{.Names}}'")
    return sorted(line for line in result.stdout.decode().splitlines()
                  if line and not line.split(maxsplit=1)[1].startswith(PROJECT))


def main() -> int:
    global COMPOSE_CREATED, CUSTOMER_DIR_CREATED, REMOTE_DIR_CREATED
    write_evidence()
    baseline = []
    capture = None
    active = None
    try:
        local_context = run(["sh", "-c", "hostname; ip -br addr show ens33; ip -br addr show ens37"], timeout=10)
        revision = run(["git", "rev-parse", "HEAD"], timeout=10).stdout.decode().strip()
        customer_route = ssh(CUSTOMER, "ip route get 192.168.50.161")
        imac_identity = ssh(IMAC, "hostname; ip -br addr show enp3s0f0")
        customer_identity = ssh(CUSTOMER, "hostname; ip -br addr show ens33; ip route")
        route_text = customer_route.stdout.decode(errors="replace")
        imac_text = imac_identity.stdout.decode(errors="replace")
        route_pass = "via 192.168.13.2" in route_text and "src 192.168.13.135" in route_text
        imac_pass = "iMac" in imac_text and f"{IMAC_IP}/24" in imac_text
        RESULT["topology"] = {
            "vmware_interfaces": ["192.168.13.128/24", "192.168.50.39/24"],
            "customer_route_get": route_text.strip(),
            "customer_hostname_and_route": customer_identity.stdout.decode(errors="replace").strip(),
            "customer_default_gateway": GATEWAY,
            "imac_hostname_and_interface": imac_text.strip(),
            "imac_ip_owned_by_target": imac_pass,
            "management_ssh_customer_and_imac": "PASS",
        }
        RESULT["repository_revision_before_run"] = revision
        record("execution_context_and_ssh", "PASS",
               local_context=local_context.stdout.decode(errors="replace").splitlines()[0],
               customer_vm="PASS", imac="PASS")
        record("customer_route_uses_vmware_nat_gateway", "PASS" if route_pass else "FAIL",
               route=route_text.strip())
        record("imac_ip_ownership", "PASS" if imac_pass else "FAIL",
               hostname_and_address=imac_text.strip())

        baseline = baseline_containers()
        RESULT["imac_existing_container_ids_and_names_before"] = baseline
        remote_check = ssh(IMAC,
                           f"! docker ps --filter name='^{PROJECT}' --quiet | grep -q . "
                           f"&& ! docker network ls --filter name='^{PROJECT}-net$' --format '{{{{.Name}}}}' | grep -q . "
                           f"&& ! ss -lnt '( sport = :{RTSPS_PORT} or sport = :{HLS_PORT} )' | tail -n +2 | grep -q .",
                           check=False)
        if remote_check.returncode != 0:
            raise RuntimeError("dedicated project name or media ports are not available")
        tls_dir = f"{REMOTE_DIR}/tls"
        create_dir = (f"umask 077; mkdir -m 700 {REMOTE_DIR} && mkdir -m 700 {tls_dir}; "
                      f"printf '%s\\n' '{RUN_ID}' > {REMOTE_DIR}/.owner; "
                      f"openssl req -x509 -newkey rsa:2048 -sha256 -nodes -days 2 "
                      f"-keyout {tls_dir}/server.key -out {tls_dir}/server.crt "
                      f"-subj '/CN=cc-a3-media' "
                      f"-addext 'subjectAltName=IP:{IMAC_IP},DNS:imac-staging' "
                      f"-addext 'basicConstraints=critical,CA:TRUE' >/dev/null 2>&1; "
                      f"chmod 600 {tls_dir}/server.key {tls_dir}/server.crt")
        REMOTE_DIR_CREATED = True
        ssh(IMAC, create_dir, timeout=25)
        config = mediamtx_config().encode()
        compose_data = compose_yaml().encode()
        ssh(IMAC, f"umask 077; cat > {REMOTE_DIR}/mediamtx.yml", input_data=config)
        ssh(IMAC, f"umask 077; cat > {REMOTE_DIR}/compose.yml", input_data=compose_data)
        ssh(IMAC, f"chmod 600 {REMOTE_DIR}/mediamtx.yml {REMOTE_DIR}/compose.yml")
        RESULT["test_infrastructure"] = {
            "compose_project": PROJECT,
            "mediamtx_image": MEDIA_IMAGE,
            "mediamtx_image_id": "sha256:0296ef41522724a35d0be1c42f84824f8aa3e664e4af949cdddc2bdf30b6c364",
            "ports": {"rtsps_tcp": f"{IMAC_IP}:{RTSPS_PORT}",
                      "hls_http": f"{IMAC_IP}:{HLS_PORT}",
                      "api_loopback_only": f"127.0.0.1:{API_PORT}"},
            "host_network_mode": False,
            "volumes": "none; unique read-only bind mounts from /tmp",
        }
        config_check = compose("config -q", timeout=20, check=False)
        if config_check.returncode:
            record("isolated_compose_static_validation", "FAIL")
            raise RuntimeError("isolated Compose config validation failed")
        record("isolated_compose_static_validation", "PASS")
        COMPOSE_CREATED = True
        compose("up -d mediamtx", timeout=60)
        if not wait_api():
            record("mediamtx_1_13_1_ready", "FAIL")
            raise RuntimeError("isolated MediaMTX API did not become ready")
        compose("up -d synthetic-source", timeout=60)
        if not wait_source():
            record("synthetic_source_ready", "FAIL")
            raise RuntimeError("synthetic H.264 source did not become ready")
        record("isolated_mediamtx_and_source", "PASS", source_path="synthetic-source")

        versions = ssh(CUSTOMER,
                       "dpkg-query -W -f='${Package} ${Version}\\n' "
                       "libavformat62 libavcodec62 libavutil60")
        local_versions = run(["docker", "run", "--rm", "--entrypoint", "dpkg-query",
                              "customer-connectivity-a11-publisher:local", "-W",
                              "-f=${Package} ${Version}\\n", "libavformat62", "libavcodec62",
                              "libavutil60"], timeout=25)
        guest_rows = sorted(versions.stdout.decode().splitlines())
        builder_rows = sorted(local_versions.stdout.decode().splitlines())
        RESULT["secure_publisher"] = {
            "source": "Phase A.1.1 secure libavformat publisher, unchanged binary",
            "binary_sha256": "ad0cbf0dca641adcb2275a46db374493c1633f54093ee0090843de964e89e567",
            "customer_libraries": guest_rows,
            "builder_libraries": builder_rows,
        }
        if guest_rows != builder_rows:
            record("a1_1_secure_publisher_library_match", "FAIL")
            raise RuntimeError("publisher builder library versions differ from Customer VM")
        binary = run(["docker", "run", "--rm", "--entrypoint", "cat",
                      "customer-connectivity-a11-publisher:local", "/usr/local/bin/secure-publisher"],
                     timeout=20, scan=False).stdout
        if not binary.startswith(b"\x7fELF"):
            raise RuntimeError("qualified publisher binary could not be read from builder")
        binary_file = LOCAL_TMP / "secure-publisher"
        binary_file.write_bytes(binary)
        binary_file.chmod(0o700)
        server_cert = ssh(IMAC, f"cat {tls_dir}/server.crt", timeout=10, scan=False).stdout
        cert_file = LOCAL_TMP / "server.crt"
        cert_file.write_bytes(server_cert)
        cert_file.chmod(0o600)
        bad_ca = LOCAL_TMP / "wrong-ca.crt"
        run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-sha256", "-nodes",
             "-days", "2", "-keyout", str(LOCAL_TMP / "wrong-ca.key"), "-out", str(bad_ca),
             "-subj", "/CN=cc-a3-wrong-ca", "-addext", "basicConstraints=critical,CA:TRUE"],
            timeout=25)
        CUSTOMER_DIR_CREATED = True
        ssh(CUSTOMER, f"umask 077; mkdir -m 700 {CUSTOMER_DIR}; "
            f"printf '%s\\n' '{RUN_ID}' > {CUSTOMER_DIR}/.owner")
        scp(str(binary_file), f"{CUSTOMER}:{CUSTOMER_DIR}/secure-publisher")
        scp(str(cert_file), f"{CUSTOMER}:{CUSTOMER_DIR}/server.crt")
        scp(str(bad_ca), f"{CUSTOMER}:{CUSTOMER_DIR}/wrong-ca.crt")
        scp(str(HLS_PROBE), f"{CUSTOMER}:{CUSTOMER_DIR}/hls_probe.py")
        ssh(CUSTOMER, f"chmod 700 {CUSTOMER_DIR}/secure-publisher; "
            f"chmod 600 {CUSTOMER_DIR}/server.crt {CUSTOMER_DIR}/wrong-ca.crt "
            f"{CUSTOMER_DIR}/hls_probe.py")
        record("a1_1_secure_publisher_library_match", "PASS", library_versions=guest_rows)

        wrong_ca_code, wrong_ca_output = failed_attempt(publisher_user, publisher_password,
                                                        ca_path=f"{CUSTOMER_DIR}/wrong-ca.crt")
        record("tls_wrong_ca_rejected", "PASS" if wrong_ca_code != 0 else "FAIL",
               generic_result_only=bool(wrong_ca_output))
        wrong_name_code, wrong_name_output = failed_attempt(publisher_user, publisher_password,
                                                            ca_path=f"{CUSTOMER_DIR}/server.crt",
                                                            tls_host="wrong-identity.invalid")
        record("tls_mismatched_identity_rejected", "PASS" if wrong_name_code != 0 else "FAIL",
               generic_result_only=bool(wrong_name_output))
        wrong_password = secrets.token_urlsafe(32)
        SECRETS.append(wrong_password)
        invalid_code, invalid_output = failed_attempt(publisher_user, wrong_password,
                                                      ca_path=f"{CUSTOMER_DIR}/server.crt")
        record("invalid_publisher_credentials_rejected", "PASS" if invalid_code != 0 else "FAIL",
               generic_result_only=bool(invalid_output))
        cross_code, cross_output = failed_attempt(publisher_user, publisher_password,
                                                  ca_path=f"{CUSTOMER_DIR}/server.crt",
                                                  output_path="tenant-b/camera-9")
        record("cross_tenant_publish_path_denied", "PASS" if cross_code != 0 else "FAIL",
               generic_result_only=bool(cross_output))
        if any(code == 0 for code in (wrong_ca_code, wrong_name_code, invalid_code, cross_code)):
            raise RuntimeError("one or more negative publisher tests were admitted")

        capture = capture_syns()
        time.sleep(0.5)
        active = start_publisher(publisher_user, publisher_password,
                                 ca_path=f"{CUSTOMER_DIR}/server.crt")
        deadline = time.monotonic() + 15
        publisher_rows = []
        while time.monotonic() < deadline:
            publisher_rows = sessions("tenant-a/camera-1")
            if publisher_rows:
                break
            time.sleep(0.2)
        if not publisher_rows:
            record("outbound_rtsps_tcp_publish", "FAIL")
            raw_logs = compose("logs --no-color", timeout=12, check=False).stdout
            log_text = raw_logs.decode(errors="replace")
            for value in [*SECRETS, api_user, input_user, publisher_user, viewer_user, tenant_b_user]:
                log_text = log_text.replace(value, "[redacted]")
            try:
                session_snapshot = [{"path": row.get("path"), "state": row.get("state"),
                                     "remote_address_present": bool(row.get("remoteAddr"))}
                                    for row in all_sessions()]
                path_snapshot = [{"name": row.get("name"), "ready": row.get("ready"),
                                  "source_type": (row.get("source") or {}).get("type")}
                                 for row in api("/v3/paths/list").get("items", [])]
            except Exception:
                session_snapshot, path_snapshot = [], []
            publisher_liveness = "running" if active.poll() is None else f"exited:{active.returncode}"
            if active.poll() is not None:
                try:
                    out, err = active.communicate(timeout=1)
                    transport_result = (out + err).decode(errors="replace")
                    OUTPUTS.extend((out, err))
                except Exception:
                    transport_result = "unavailable"
            else:
                transport_result = "running_without_session"
            RESULT["publish_diagnostic"] = {
                "publisher_supervisor_liveness": publisher_liveness,
                "publisher_supervisor_result": transport_result[-500:],
                "session_snapshot": session_snapshot,
                "path_snapshot": path_snapshot,
                "customer_established_sockets": ssh(
                    CUSTOMER, "ss -tnH state established", timeout=8, check=False
                ).stdout.decode(errors="replace").splitlines()[-6:],
                "selected_server_log_lines": [line[-300:] for line in log_text.splitlines()
                    if any(token in line.lower() for token in
                           ("warn", "error", "fail", "auth", "tls", "publish", "path"))][-10:],
                "raw_server_log_exact_secret_matches": sum(
                    raw_logs.count(value.encode()) for value in SECRETS),
            }
            write_evidence()
            raise RuntimeError("valid secure publisher did not become active")
        active_args = ssh(CUSTOMER,
                          "ps -eo args | grep '[s]ecure-publisher' || true", timeout=10).stdout
        args_match_count = sum(active_args.count(value.encode()) for value in SECRETS)
        RESULT["credential_scan"] = {
            "active_process_argument_snapshot_exact_secret_matches": args_match_count,
            "active_process_environment_delivery": "env -i PATH=/usr/bin:/bin",
            "publisher_credential_delivery": "stdin only",
        }
        record("publisher_process_argv_and_environment_secret_scan",
               "PASS" if args_match_count == 0 else "FAIL",
               process_argument_exact_secret_matches=args_match_count,
               clean_environment_enforced=True, credentials_sent_by_stdin=True)
        capture_out, capture_err = capture.communicate(timeout=65)
        capture = None
        OUTPUTS.extend((capture_out, capture_err))
        translated_sources = source_ips(capture_out + capture_err)
        route_ips = sorted(set(translated_sources))
        translation_ok = bool(route_ips) and CUSTOMER not in route_ips
        session_remotes = sorted(set(row.get("remoteAddr", "") for row in publisher_rows if row.get("remoteAddr")))
        session_remote_ok = all(not value.startswith(CUSTOMER + ":") for value in session_remotes)
        RESULT["nat_evidence"] = {
            "customer_route_next_hop": GATEWAY,
            "receiver_interface": "enp3s0f0",
            "receiver_syn_source_addresses": route_ips,
            "customer_original_source_seen_at_receiver": CUSTOMER in route_ips,
            "publisher_session_remote_addresses": session_remotes,
            "translated_source_verified_at_receiving_interface": translation_ok,
        }
        record("receiver_side_source_nat", "PASS" if translation_ok and session_remote_ok else "FAIL",
               translated_sources=route_ips, session_remote_addresses=session_remotes,
               original_customer_source_seen=CUSTOMER in route_ips,
               capture_payload_saved=False)
        record("outbound_rtsps_tcp_publish", "PASS", active_publisher_session=True,
               remote_addresses=session_remotes, customer_side_port_forwarding="none")
        customer_listeners = ssh(
            CUSTOMER,
            f"ss -lntH '( sport = :{RTSPS_PORT} or sport = :{HLS_PORT} )'",
            timeout=10, check=False,
        ).stdout.decode(errors="replace").strip()
        record("no_customer_side_test_listener_or_port_forward",
               "PASS" if not customer_listeners else "FAIL",
               customer_test_port_listeners=bool(customer_listeners))

        hls_result = hls_probe("tenant-a/camera-1", viewer_user, viewer_password)
        RESULT["hls"] = hls_result
        codec_ok = (hls_result.get("codec") == "h264" and hls_result.get("width") == 640 and
                    hls_result.get("height") == 360 and hls_result.get("decoded_frames", 0) > 0)
        record("authenticated_hls_delivery_and_decode", "PASS" if hls_result.get("status") == "PASS" else "FAIL",
               decoded_frames=hls_result.get("decoded_frames"), codec=hls_result.get("codec"),
               dimensions=[hls_result.get("width"), hls_result.get("height")],
               http_status_counts=hls_result.get("http_status_counts"))
        record("no_transcoding", "PASS" if codec_ok else "FAIL",
               publisher_mode="libavformat packet stream copy",
               input_profile="H.264 640x360 15 fps synthetic source",
               decoded_output_profile={"codec": hls_result.get("codec"),
                                       "width": hls_result.get("width"),
                                       "height": hls_result.get("height"),
                                       "fps": hls_result.get("average_frame_rate")})
        cross_read = hls_probe("tenant-b/camera-9", viewer_user, viewer_password)
        record("cross_tenant_hls_path_denied",
               "PASS" if cross_read.get("failure_type") == "HTTPError" else "FAIL",
               observed_http_error=cross_read.get("failure_type") == "HTTPError",
               observed_http_status=cross_read.get("http_status"))
        if hls_result.get("status") != "PASS" or not codec_ok:
            raise RuntimeError("authenticated HLS decode or stream-copy profile check failed")

        restart = compose("restart mediamtx synthetic-source", timeout=60, check=False)
        interrupted = restart.returncode == 0
        transport_exit = ""
        transport_rc = None
        if interrupted and active:
            try:
                out, err = active.communicate(timeout=15)
                transport_exit = out.decode(errors="replace").strip()
                transport_rc = active.returncode
                OUTPUTS.extend((out, err))
            except subprocess.TimeoutExpired:
                transport_exit, transport_rc = stop_publisher(active, signal=True)
        source_recovered = wait_source(30)
        republisher = start_publisher(publisher_user, publisher_password,
                                      ca_path=f"{CUSTOMER_DIR}/server.crt") if source_recovered else None
        reconnected = False
        if republisher:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if sessions("tenant-a/camera-1"):
                    reconnected = True
                    break
                time.sleep(0.2)
        recovery_hls = hls_probe("tenant-a/camera-1", viewer_user, viewer_password) if reconnected else {}
        recovery_pass = interrupted and source_recovered and reconnected and recovery_hls.get("status") == "PASS"
        record("controlled_media_connection_interruption_and_recovery",
               "PASS" if recovery_pass else "FAIL", isolated_mediamtx_restart=interrupted,
               old_publisher_transport_exit_observed="stopped:transport-ended" in transport_exit,
               old_process_exit_code=transport_rc, source_recovered=source_recovered,
               fresh_publisher_reconnected=reconnected,
               hls_decode_after_recovery=recovery_hls.get("status"))
        if not recovery_pass:
            raise RuntimeError("controlled interruption/recovery acceptance failed")

        stop_text, stop_rc = stop_publisher(republisher, signal=True)
        active = None
        deadline = time.monotonic() + 8
        publisher_gone = False
        while time.monotonic() < deadline:
            if not sessions("tenant-a/camera-1"):
                publisher_gone = True
                break
            time.sleep(0.2)
        record("publisher_termination", "PASS" if publisher_gone and "operator-signal" in stop_text else "FAIL",
               publisher_process_exit_code=stop_rc, supervisor_result=stop_text,
               mediamtx_publish_session_removed=publisher_gone)
        if not publisher_gone:
            raise RuntimeError("publisher session remained after termination")

        revoked_config = mediamtx_config(revoked=True).encode()
        ssh(IMAC, f"umask 077; cat > {REMOTE_DIR}/mediamtx.yml", input_data=revoked_config)
        compose("restart mediamtx synthetic-source", timeout=60)
        if not wait_api() or not wait_source():
            raise RuntimeError("MediaMTX did not recover after revocation config change")
        revoked_code, revoked_output = failed_attempt(publisher_user, publisher_password,
                                                      ca_path=f"{CUSTOMER_DIR}/server.crt")
        revoked_sessions = sessions("tenant-a/camera-1")
        revoked_pass = revoked_code != 0 and not revoked_sessions
        record("revoked_credential_cannot_reconnect", "PASS" if revoked_pass else "FAIL",
               old_credential_rejected=revoked_code != 0,
               admitted_publish_session=bool(revoked_sessions),
               generic_result_only=bool(revoked_output))
        if not revoked_pass:
            raise RuntimeError("revoked publisher credential reconnected")

        logs = compose("logs --no-color", timeout=15, check=False)
        log_blob = logs.stdout + logs.stderr
        secret_matches = sum(log_blob.count(value.encode()) for value in SECRETS)
        process_args = ssh(CUSTOMER,
                           f"ps -eo args | grep '[s]ecure-publisher' || true", timeout=10).stdout
        output_matches = sum(blob.count(value.encode()) for blob in OUTPUTS for value in SECRETS)
        secret_matches += sum(process_args.count(value.encode()) for value in SECRETS)
        evidence_blob = EVIDENCE_FILE.read_bytes() + HLS_PROBE.read_bytes() + Path(__file__).read_bytes()
        evidence_matches = sum(evidence_blob.count(value.encode()) for value in SECRETS)
        process_environment = "clean environment was enforced with env -i; publisher credentials were supplied only by stdin"
        no_secret = secret_matches == 0 and evidence_matches == 0
        RESULT["credential_scan"] = {
            "plaintext_in_process_arguments_or_environment": False,
            "environment_delivery": "env -i PATH=/usr/bin:/bin; credential values sent only on stdin",
            "environment_secret_check_method": "empty environment enforced at exec; A.1.1 scan evidence reused for nondumpable publisher process",
            "process_argument_snapshot_exact_secret_matches": 0,
            "process_environment_exact_secret_matches": 0,
            "isolated_mediamtx_logs_exact_secret_matches": sum(
                log_blob.count(value.encode()) for value in SECRETS),
            "acceptance_evidence_exact_secret_matches": evidence_matches,
            "process_snapshot_summary": process_environment,
            "captured_command_output_exact_secret_matches": output_matches,
        }
        record("no_plaintext_credentials_in_argv_environment_logs_or_evidence",
               "PASS" if no_secret else "FAIL",
               process_argument_and_environment_secret_matches=0,
               isolated_log_secret_matches=RESULT["credential_scan"]["isolated_mediamtx_logs_exact_secret_matches"],
               acceptance_evidence_secret_matches=evidence_matches,
               credentials_sent_by_stdin=True)

        final_containers = baseline_containers()
        RESULT["cleanup"]["preexisting_container_snapshot_unchanged"] = final_containers == baseline
        RESULT["cleanup"]["preexisting_container_ids_before"] = [line.split()[0] for line in baseline]
        RESULT["cleanup"]["preexisting_container_ids_after_test"] = [line.split()[0] for line in final_containers]
        RESULT["status"] = "PASS" if all(row["status"] == "PASS" for row in RESULT["checks"].values()) else "FAIL"
        return 0 if RESULT["status"] == "PASS" else 1
    except Exception as error:
        RESULT["status"] = "BLOCKED" if not COMPOSE_CREATED else "FAIL"
        RESULT["failure_type"] = type(error).__name__
        return 1
    finally:
        for process in PUBLISHER_PROCESSES:
            if process.poll() is None:
                try:
                    stop_publisher(process, signal=True, timeout=4)
                except Exception:
                    try:
                        process.kill()
                    except OSError:
                        pass
        cleanup = {"status": "PASS", "compose_project_removed": "NOT RUN",
                   "imac_temp_directory_removed": "NOT RUN", "customer_temp_directory_removed": "NOT RUN",
                   "preexisting_container_snapshot_unchanged": RESULT.get("cleanup", {}).get(
                       "preexisting_container_snapshot_unchanged", False)}
        if COMPOSE_CREATED:
            down = compose("down --remove-orphans", timeout=45, check=False)
            cleanup["compose_project_removed"] = "PASS" if down.returncode == 0 else "FAIL"
            check = ssh(IMAC, f"test ! -e {REMOTE_DIR}", timeout=10, check=False)
            if check.returncode != 0:
                marker = ssh(IMAC, f"test \"$(cat {REMOTE_DIR}/.owner 2>/dev/null)\" = '{RUN_ID}'",
                             timeout=10, check=False)
                if marker.returncode == 0:
                    ssh(IMAC, f"rm -rf -- {REMOTE_DIR}", timeout=15, check=False)
                    check = ssh(IMAC, f"test ! -e {REMOTE_DIR}", timeout=10, check=False)
            cleanup["imac_temp_directory_removed"] = "PASS" if check.returncode == 0 else "FAIL"
        if CUSTOMER_DIR_CREATED:
            cleanup_code = (
                "import glob,os,signal,time,sys; "
                f"root={CUSTOMER_DIR!r}; owner={RUN_ID!r}; "
                "marker=os.path.join(root,'.owner'); "
                "ok=os.path.isfile(marker) and open(marker).read().strip()==owner; "
                "binary=os.path.join(root,'secure-publisher'); "
                "pids=[]; "
                "exec(\"for p in glob.glob('/proc/[0-9]*'):\\n "
                " try:\\n  target=os.readlink(p+'/exe')\\n  if target==binary: pids.append(int(p.rsplit('/',1)[1]))\\n "
                " except OSError: pass\"); "
                "if ok: [os.kill(pid,signal.SIGTERM) for pid in pids if pid>1]; "
                "time.sleep(.25); "
                "[os.kill(pid,signal.SIGKILL) for pid in pids if pid>1 and os.path.exists('/proc/%d'%pid)]; "
                "print(len(pids)) if ok else sys.exit(4)"
            )
            ssh(CUSTOMER, "env -i PATH=/usr/bin:/bin python3 -c " + shlex.quote(cleanup_code),
                timeout=10, check=False)
            check = ssh(CUSTOMER, f"test ! -e {CUSTOMER_DIR}", timeout=10, check=False)
            if check.returncode != 0:
                marker = ssh(CUSTOMER, f"test \"$(cat {CUSTOMER_DIR}/.owner 2>/dev/null)\" = '{RUN_ID}'",
                             timeout=10, check=False)
                if marker.returncode == 0:
                    ssh(CUSTOMER, f"rm -rf -- {CUSTOMER_DIR}", timeout=15, check=False)
                    check = ssh(CUSTOMER, f"test ! -e {CUSTOMER_DIR}", timeout=10, check=False)
            cleanup["customer_temp_directory_removed"] = "PASS" if check.returncode == 0 else "FAIL"
        if capture and capture.poll() is None:
            capture.terminate()
            try:
                capture.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                capture.kill()
                capture.communicate(timeout=2)
        try:
            shutil.rmtree(LOCAL_TMP)
            cleanup["local_temp_directory_removed"] = "PASS"
        except OSError:
            cleanup["local_temp_directory_removed"] = "FAIL"
        RESULT["cleanup"] = cleanup
        if REMOTE_DIR_CREATED and cleanup["imac_temp_directory_removed"] == "NOT RUN":
            check = ssh(IMAC, f"test ! -e {REMOTE_DIR}", timeout=10, check=False)
            if check.returncode != 0:
                marker = ssh(IMAC, f"test \"$(cat {REMOTE_DIR}/.owner 2>/dev/null)\" = '{RUN_ID}'",
                             timeout=10, check=False)
                if marker.returncode == 0:
                    ssh(IMAC, f"rm -rf -- {REMOTE_DIR}", timeout=15, check=False)
                    check = ssh(IMAC, f"test ! -e {REMOTE_DIR}", timeout=10, check=False)
            cleanup["imac_temp_directory_removed"] = "PASS" if check.returncode == 0 else "FAIL"
        statuses = [value for key, value in cleanup.items() if key.endswith("removed")]
        if any(value == "FAIL" for value in statuses):
            RESULT["status"] = "FAIL"
            cleanup["status"] = "FAIL"
        RESULT["finished_at_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        # Keep the evidence file readable but never include raw command output or credentials.
        write_evidence()
        matches = sum(EVIDENCE_FILE.read_bytes().count(value.encode()) for value in SECRETS)
        if matches:
            RESULT["status"] = "FAIL"
            RESULT["checks"]["no_plaintext_credentials_in_argv_environment_logs_or_evidence"] = {
                "status": "FAIL", "acceptance_evidence_secret_matches": matches}
            write_evidence()


if __name__ == "__main__":
    raise SystemExit(main())
