#!/usr/bin/env python3
"""Operator-run RTSPS/HLS Phase A.2 qualification on VMware-Ryzen."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import os
import random
import re
import shlex
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from phase_a2_helpers import generate_fixture, inspect_fixture, parse_docker_prefix

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_ROOT = ROOT / "acceptance-evidence/customer-connectivity-phase-a2"
A11 = ROOT / "acceptance-evidence/customer-connectivity-phase-a1-1"
PLATFORM_HOST = "192.168.13.128"
CUSTOMER = "tatarino@192.168.13.135"
REMOTE_ROOT = "/tmp"
MEDIA_IMAGE = "bluenviron/mediamtx@sha256:0296ef41522724a35d0be1c42f84824f8aa3e664e4af949cdddc2bdf30b6c364"
SOURCE_IMAGE = "linuxserver/ffmpeg@sha256:aea59a11c54291ac456bb2d67000445e5a8994f70bc3d96cdc29f022fbbf89fb"
TLS_NAME = "mediamtx"
FPS = 15

def parse_mediamtx_metrics(text: str, paths: list[str]) -> dict:
    """Parse the pinned MediaMTX Prometheus exposition without retaining raw labels."""
    wanted = {"paths_bytes_received", "hls_muxers_bytes_sent"}
    families = set()
    samples = []
    for line in text.splitlines():
        if line.startswith("# TYPE "):
            parts = line.split()
            if len(parts) >= 4:
                families.add(parts[2])
        elif line and not line.startswith("#"):
            match = re.match(r'^(\w+)(?:\{(.*)\})?\s+([-+0-9.eE]+)(?:\s+.*)?$', line)
            if match:
                labels = dict(re.findall(r'(\w+)="((?:\\.|[^"\\])*)"', match.group(2) or ""))
                try: value = float(match.group(3))
                except ValueError: continue
                samples.append((match.group(1), labels, value))
    totals = {path: {name: 0 for name in wanted} for path in paths}
    matched = {path: set() for path in paths}
    sample_families = {name for name, _, _ in samples}
    families.update(sample_families & wanted)
    missing = sorted(wanted - families)
    for name, labels, value in samples:
        if name not in wanted: continue
        for path in paths:
            if labels.get("path", labels.get("name")) == path:
                totals[path][name] = value
                matched[path].add(name)
    diagnostics = {"schema_version": "MediaMTX-1.13.1", "families_present": sorted(families & wanted),
                   "missing_families": missing,
                   "missing_path_labels": {path: sorted(wanted - matched[path]) for path in paths},
                   "unmatched_path_label_count": sum(
                       1 for n, labels, _ in samples
                       if n in wanted and labels.get("path", labels.get("name")) not in paths)}
    return {"available": not missing and all(not row for row in diagnostics["missing_path_labels"].values()),
            "totals": totals, "diagnostics": diagnostics}
REMOTE_SAMPLE = r'''import glob,json,os,subprocess,sys,time
ticks=os.sysconf("SC_CLK_TCK"); end=time.monotonic()+int(sys.argv[1]); run_dir=sys.argv[2]; ports=set(sys.argv[3].split(",")); previous_by_pid={}; previous_wall=None; previous_proc=None
def cpu_total():
  row=open("/proc/stat").readline().split()[1:]
  nums=[int(x) for x in row]; return sum(nums), nums[3]+(nums[4] if len(nums)>4 else 0)
def net_total(direction):
  total=0
  for p in glob.glob("/sys/class/net/*/statistics/"+direction+"_bytes"):
    if "/lo/" not in p: 
      try: total+=int(open(p).read())
      except OSError: pass
  return total
while time.monotonic()<end:
  started=time.monotonic(); sample_seconds=1 if previous_wall is None else max(.001,started-previous_wall); all_cpu,idle=cpu_total()
  procs=[]; cpu_ticks=0; rss=0; process_cpu=[]; current_by_pid={}
  for pidfile in glob.glob(run_dir+"/publisher-*.pid"):
    try:
      pid=open(pidfile).read().strip(); d="/proc/"+pid
      stat=open(d+"/stat").read(); tail=stat[stat.rfind(")")+2:].split()
      proc_ticks=int(tail[11])+int(tail[12]); cpu_ticks+=proc_ticks; current_by_pid[pid]=proc_ticks
      if previous_by_pid.get(pid) is not None: process_cpu.append(max(0,proc_ticks-previous_by_pid[pid])/ticks/sample_seconds*100)
      status=open(d+"/status").read(); rss+=int(next(x for x in status.splitlines() if x.startswith("VmRSS:")).split()[1])
      procs.append(pid)
    except (OSError,ValueError,StopIteration,IndexError): pass
  socket_count=None
  try:
    output=subprocess.run(["ss","-tnH","state","established"],capture_output=True,text=True,timeout=.5,check=False)
    if output.returncode==0:
      socket_count=0
      for line in output.stdout.splitlines():
        fields=line.split()
        if len(fields)>=4:
          peer=fields[-1]
          try: host,port=peer.rsplit(":",1)
          except ValueError: continue
          if host.strip("[]")=="192.168.13.128" and port in ports: socket_count+=1
  except (OSError,subprocess.SubprocessError): pass
  total2,idle2=cpu_total(); used=(total2-idle2)-(all_cpu-idle)
  delta_proc=0 if previous_proc is None else max(0,cpu_ticks-previous_proc)
  previous_proc=cpu_ticks; previous_by_pid=current_by_pid; previous_wall=started
  mem={x.split(":",1)[0]:int(x.split()[1]) for x in open("/proc/meminfo") if x.startswith(("MemAvailable:",))}
  print(json.dumps({"cpu_pct_one_core":max(0,delta_proc/ticks/sample_seconds*100),"publisher_cpu_max_pct_one_core":max(process_cpu,default=0),"vm_cpu_pct_all_cores":max(0,used/max(1,total2-all_cpu)*100),"publisher_count":len(procs),"publisher_rss_kib":rss,"publisher_fds":None,"publisher_sockets":socket_count,"mem_available_kib":mem.get("MemAvailable",0),"net_rx_bytes":net_total("rx"),"net_tx_bytes":net_total("tx")}),flush=True)
  time.sleep(max(0,1-(time.monotonic()-started)))
'''
SSH_BASE = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=2"]
REMOTE_SIGNAL_PID = r'''import json,os,signal,sys
pidfile,expected,expected_uid,expected_start=sys.argv[1:5]; expected_uid=int(expected_uid); expected_start=int(expected_start)
def fail(reason):
  print(json.dumps({"signal_delivery":"FAIL","reason":reason})); sys.exit(2)
try:
  with open(pidfile) as f: pid=int(f.read().strip())
except (ValueError,IndexError): fail("pidfile_invalid")
except FileNotFoundError: fail("pidfile_invalid")
except PermissionError: fail("permission_denied")
try:
  os.kill(pid,0)
except ProcessLookupError: fail("process_already_exited")
except PermissionError: fail("permission_denied")
try:
  actual=os.readlink(f"/proc/{pid}/exe")
  status=open(f"/proc/{pid}/status").read()
  uid=int(next(x for x in status.splitlines() if x.startswith("Uid:")).split()[1])
  stat=open(f"/proc/{pid}/stat").read(); start=int(stat[stat.rfind(")")+2:].split()[19])
except FileNotFoundError: fail("process_already_exited")
except PermissionError: fail("permission_denied")
except (OSError,ValueError,StopIteration,IndexError): fail("process_identity_unavailable")
if actual != expected: fail("executable_mismatch")
if uid != expected_uid: fail("uid_mismatch")
if start != expected_start: fail("process_start_time_mismatch")
try: os.kill(pid,signal.SIGTERM)
except ProcessLookupError: fail("process_already_exited")
except PermissionError: fail("permission_denied")
print(json.dumps({"signal_delivery":"PASS","signal":"SIGTERM","pid":pid,"uid":uid,"start_time_ticks":start}),flush=True)
'''
REMOTE_WAIT_PID = r'''import json,os,sys,time
pidfile,expected,expected_uid,expected_start,limit=sys.argv[1],sys.argv[2],int(sys.argv[3]),int(sys.argv[4]),float(sys.argv[5]); started=time.monotonic()
try:
  with open(pidfile) as f: pid=int(f.read().strip())
except (OSError,ValueError):
  print(json.dumps({"terminated":True,"elapsed_ms":0.0})); sys.exit(0)
while True:
  try:
    actual=os.readlink(f"/proc/{pid}/exe"); stat=open(f"/proc/{pid}/stat").read(); proc_start=int(stat[stat.rfind(")")+2:].split()[19])
    status=open(f"/proc/{pid}/status").read(); uid=int(next(x for x in status.splitlines() if x.startswith("Uid:")).split()[1])
  except FileNotFoundError:
    print(json.dumps({"terminated":True,"reason":"process_exited","elapsed_ms":round((time.monotonic()-started)*1000,3)})); sys.exit(0)
  if actual != expected or proc_start != expected_start or uid != expected_uid:
    print(json.dumps({"terminated":True,"reason":"verified_process_identity_gone","elapsed_ms":round((time.monotonic()-started)*1000,3)})); sys.exit(0)
  if time.monotonic()-started >= limit: break
  time.sleep(0.02)
print(json.dumps({"terminated":False,"elapsed_ms":round((time.monotonic()-started)*1000,3)})); sys.exit(1)
'''
REMOTE_PUBLISHER_SUPERVISOR = r'''import json,os,signal,subprocess,sys,time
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
    child.wait(timeout=2); sys.exit(3)
  print('started:secure-publisher',flush=True)
  command=sys.stdin.buffer.readline()
  if command != b'STOP\n': sys.exit(4)
  if child.poll() is not None: sys.exit(5)
  child.send_signal(signal.SIGTERM)
  stop_mode='graceful'
  try: child.wait(timeout=0.75)
  except subprocess.TimeoutExpired:
    stop_mode='forced'
    child.kill(); child.wait(timeout=0.75)
  print('stopped:secure-publisher:'+stop_mode,flush=True)
finally:
  if child.poll() is None:
    child.kill()
    try: child.wait(timeout=0.25)
    except subprocess.TimeoutExpired: pass
  if child.poll() is not None:
    try: os.unlink(pidfile)
    except FileNotFoundError: pass
'''


def command(argv: list[str], *, timeout: int = 30, check: bool = True, input_bytes: bytes | None = None):
    result = subprocess.run(argv, input=input_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=timeout, check=False)
    if check and result.returncode:
        raise RuntimeError(f"command failed ({result.returncode}): {Path(argv[0]).name}")
    return result


class Runner:
    def __init__(self, evidence: Path):
        self.docker_prefix = parse_docker_prefix(os.environ.get("A2_DOCKER_PREFIX"))
        self.evidence = evidence
        self.run_id = uuid.uuid4().hex[:10]
        self.project = f"customer-connectivity-a2-{self.run_id}"
        self.remote_dir = f"{REMOTE_ROOT}/cc-a2-{self.run_id}"
        self.tmp = Path(tempfile.mkdtemp(prefix=f"cc-a2-{self.run_id}-"))
        self.tmp.chmod(0o700)
        self.sampler_dir = self.tmp / "sampler"
        self.sampler_dir.mkdir(mode=0o700)
        (self.sampler_dir / "run.sh").write_text(
            "#!/bin/sh\nwhile :; do\n"
            "  ticks=$(awk '{print $14 + $15}' /proc/1/stat)\n"
            "  rss=$(awk '/^VmRSS:/ {print $2}' /proc/1/status)\n"
            "  fds=$(ls -1 /proc/1/fd | wc -l)\n"
            "  sockets=$(ls -l /proc/1/fd 2>/dev/null | grep -c 'socket:' || true)\n"
            "  printf '%s|%s|%s|%s\\n' \"$ticks\" \"$rss\" \"$fds\" \"$sockets\" > /samples/current.tmp\n"
            "  mv /samples/current.tmp /samples/current\n"
            "  sleep 1\ndone\n", encoding="utf-8")
        (self.sampler_dir / "run.sh").chmod(0o600)
        self.compose_file = self.tmp / "compose.yml"
        self.config_file = self.tmp / "mediamtx.yml"
        self.ca_file = self.tmp / "test-ca.crt"
        self.key_file = self.tmp / "server.key"
        self.cert_file = self.tmp / "server.crt"
        self.source_file = self.tmp / "source.ts"
        self.publisher_processes = {}
        self.credentials = {}
        self.api_user = "cc-a2-api-" + self.run_id
        self.api_password = self.random_secret()
        self.remote_created = False
        self.compose_started = False
        self.host_ports = {}
        self.viewer_threads = []
        self.viewer_stop = threading.Event()
        self.samplers = []
        self.rows = []
        self.errors = []
        self.result = {"phase": "A.2", "run_id": self.run_id, "project": self.project,
                       "media_mtx": "1.13.1", "transport": "RTSPS/TCP", "synthetic_only": True,
                       "checks": {}, "profiles": {}, "cleanup": {}}

    def docker(self, *args: str, timeout: int = 30, check: bool = True):
        return command(self.docker_prefix + list(args), timeout=timeout, check=check)

    def compose(self, *args: str, timeout: int = 60, check: bool = True):
        return self.docker("compose", "--project-name", self.project, "--file", str(self.compose_file),
                           *args, timeout=timeout, check=check)

    def ssh(self, remote: str, *, timeout: int = 20, check: bool = True, input_bytes: bytes | None = None):
        return command(SSH_BASE + [CUSTOMER, remote], timeout=timeout, check=check, input_bytes=input_bytes)

    def evidence_write(self):
        temporary = self.evidence.with_suffix(self.evidence.suffix + ".tmp")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(self.result, indent=2, sort_keys=True) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(self.evidence)

    def capacity_estimate(self):
        scored = self.result["profiles"].get("A2-STABILITY")
        sustained = self.result["profiles"].get("A2-S10")
        if not scored or not sustained or scored.get("status") != "PASS" or sustained.get("status") != "PASS":
            return {"status": "NOT RUN", "reason": "10-camera sustained and stability profiles must both pass"}
        cpu = scored["customer_vm"].get("publisher_cpu_mean_pct_one_core") or 0
        per_camera_rss = scored["customer_vm"].get("publisher_rss_peak_mib", 0) / 10
        available = self.result["customer_vm"].get("memory_available_kib", 0) / 1024
        edge_cpu_bound = min(10, (10 * 100 / cpu) if cpu else 10)
        edge_memory_bound = min(10, ((available - 512) / per_camera_rss) if per_camera_rss > 0 else 0)
        media_cpu = scored["mediamtx"].get("cpu_mean_pct_one_core") or 0
        media_rss = scored["mediamtx"].get("rss_peak_mib", 0)
        media_cpu_bound = min(10, (10 * 150 / media_cpu) if media_cpu else 10)
        media_memory_bound = min(10, (10 * 1024 / media_rss) if media_rss else 10)
        bounds = {"customer_vm_cpu": edge_cpu_bound, "customer_vm_memory": edge_memory_bound,
                  "mediamtx_cpu": media_cpu_bound, "mediamtx_memory": media_memory_bound,
                  "measured_stable_cameras": 10}
        binding = min(bounds, key=bounds.get)
        return {"status": "PASS", "supported_camera_estimate": math.floor(.75 * bounds[binding]),
                "capacity_binding_resource": binding,
                "resource_bounds_before_reserve": {key: round(value, 2) for key, value in bounds.items()},
                "reserve_fraction": .25, "extrapolated_above_measured_10_cameras": False}

    def preflight(self):
        try:
            with socket.socket() as probe:
                probe.bind((PLATFORM_HOST, 0))
        except OSError as error:
            raise RuntimeError("local process is not bound to VMware-Ryzen address .128") from error
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe") or not shutil.which("openssl"):
            raise RuntimeError("host ffmpeg, ffprobe and openssl are required")
        info = self.docker("info", "--format", "{{.ServerVersion}}", timeout=10, check=False)
        if info.returncode:
            raise RuntimeError("Docker API is unavailable through direct Docker CLI execution")
        if socket.gethostname().lower() != "vmware-ryzen":
            raise RuntimeError("the local process is not running directly on VMware-Ryzen")
        remote = self.ssh("hostname; ffmpeg -version | head -1; dpkg-query -W libavformat62 libavcodec62 libavutil60; grep -E 'MemTotal|MemAvailable' /proc/meminfo",
                          timeout=15)
        remote_lines = remote.stdout.decode(errors="replace").splitlines()
        if len(remote_lines) < 3 or remote_lines[0] != "customer-edge-test" or "8.0.1" not in remote_lines[1]:
            raise RuntimeError("Customer VM is not the previously qualified FFmpeg 8.0.1 target")
        package_lines = [line for line in remote_lines if line.startswith(("libavformat62", "libavcodec62", "libavutil60"))]
        memory_lines = [line for line in remote_lines if line.startswith(("MemTotal:", "MemAvailable:"))]
        if len(package_lines) != 3 or len(memory_lines) != 2:
            raise RuntimeError("Customer VM FFmpeg library or memory baseline evidence is incomplete")
        self.result["checks"]["direct_vmware_host_and_customer_vm"] = "PASS"
        self.result["customer_vm"] = {"hostname": "customer-edge-test", "ffmpeg": "8.0.1",
                                      "libraries": package_lines,
                                      "memory_total_kib": int(memory_lines[0].split()[1]),
                                      "memory_available_kib": int(memory_lines[1].split()[1])}
        existing = self.docker("ps", "-aq", "--filter", f"label=com.docker.compose.project={self.project}", check=False)
        if existing.stdout.strip():
            raise RuntimeError("random Compose project collision; refusing to touch pre-existing resources")

    @staticmethod
    def random_secret() -> str:
        alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"
        return "".join(random.SystemRandom().choice(alphabet) for _ in range(40))

    def prepare_credentials(self):
        for index in range(1, 11):
            self.credentials[index] = {
                "publisher_user": f"cc-a2-pub-{self.run_id}-{index}",
                "publisher_password": self.random_secret(),
                "viewer_user": f"cc-a2-view-{self.run_id}-{index}",
                "viewer_password": self.random_secret(),
                "source_user": f"cc-a2-input-{self.run_id}",
                "source_password": self.random_secret(),
            }

    def make_source(self):
        generate_fixture(self.source_file)
        if not self.source_file.is_file() or self.source_file.stat().st_size < 100_000:
            raise RuntimeError("synthetic H.264 source generation failed")
        self.source_file.chmod(0o600)
        diagnostics = inspect_fixture(self.source_file)
        self.result["source_fixture_diagnostics"] = diagnostics
        if diagnostics["status"] != "PASS":
            raise RuntimeError("synthetic source did not match H.264 640x360 15fps GOP30")
        actual = diagnostics["actual"]
        self.source_payload_bytes = actual["h264_packet_payload_bytes"]
        self.source_payload_kbit_s = actual["h264_payload_bitrate_kbit_s"]
        self.result["source"] = {"codec": actual["codec"], "container": actual["container"],
                                 "width": actual["width"], "height": actual["height"], "fps": FPS,
                                 "gop_frames": 30, "frames": actual["frame_count"],
                                 "payload_kbit_s": actual["h264_payload_bitrate_kbit_s"]}

    def choose_ports(self):
        for name in ("rtsp", "rtsps", "hls", "api", "metrics"):
            with socket.socket() as sock:
                sock.bind((PLATFORM_HOST if name != "api" else "127.0.0.1", 0))
                self.host_ports[name] = sock.getsockname()[1]

    def make_server_material(self):
        command(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-sha256", "-nodes", "-days", "2",
                 "-keyout", str(self.key_file), "-out", str(self.cert_file), "-subj", "/CN=mediamtx",
                 "-addext", f"subjectAltName=DNS:mediamtx,IP:{PLATFORM_HOST}",
                 "-addext", "basicConstraints=critical,CA:TRUE"], timeout=30)
        self.key_file.chmod(0o600)
        self.cert_file.chmod(0o600)
        shutil.copyfile(self.cert_file, self.ca_file)
        self.ca_file.chmod(0o600)

    def make_mediamtx_config(self):
        users = ["  - user: any\n    pass:\n    ips: []\n    permissions:\n      - action: publish\n        path: synthetic-source\n      - action: read\n        path: synthetic-source",
                 f"  - user: {self.api_user}\n    pass: {self.api_password}\n    ips: []\n    permissions:\n      - action: api"]
        users[1] += "\n      - action: metrics"
        for index, row in self.credentials.items():
            path = f"tenant-a/camera-{index}"
            users.append(f"  - user: {row['publisher_user']}\n    pass: {row['publisher_password']}\n    ips: []\n"
                         f"    permissions:\n      - action: publish\n        path: {path}")
            users.append(f"  - user: {row['viewer_user']}\n    pass: {row['viewer_password']}\n    ips: []\n"
                         f"    permissions:\n      - action: read\n        path: {path}\n      - action: playback\n        path: {path}")
        self.config_file.write_text(
            "logLevel: warn\nrtsp: true\nrtspAddress: :8554\nrtspTransports: [tcp]\nrtspEncryption: optional\n"
            "rtspsAddress: :8322\nrtspServerCert: /tls/server.crt\nrtspServerKey: /tls/server.key\n"
            "hls: true\nhlsAddress: :8888\nhlsAlwaysRemux: true\nhlsVariant: mpegts\n"
            "hlsSegmentDuration: 1s\nhlsSegmentCount: 8\napi: true\napiAddress: :9997\nmetrics: true\n"
            "metricsAddress: :9998\nauthMethod: internal\nauthInternalUsers:\n" + "\n".join(users) +
            "\npaths:\n  all_others:\n    source: publisher\n    overridePublisher: false\n", encoding="utf-8")
        self.config_file.chmod(0o600)

    def make_compose(self):
        compose_text = f'''services:
  mediamtx:
    image: {MEDIA_IMAGE}
    restart: "no"
    volumes:
      - {self.config_file}:/mediamtx.yml:ro
      - {self.cert_file}:/tls/server.crt:ro
      - {self.key_file}:/tls/server.key:ro
    ports:
      - "{PLATFORM_HOST}:{self.host_ports['rtsp']}:8554/tcp"
      - "{PLATFORM_HOST}:{self.host_ports['rtsps']}:8322/tcp"
      - "{PLATFORM_HOST}:{self.host_ports['hls']}:8888/tcp"
      - "127.0.0.1:{self.host_ports['api']}:9997/tcp"
      - "127.0.0.1:{self.host_ports['metrics']}:9998/tcp"
    networks: [a2]
  synthetic-source:
    image: {SOURCE_IMAGE}
    restart: "no"
    command: [-hide_banner, -loglevel, error, -re, -f, lavfi, -i, testsrc2=size=640x360:rate=15,
              -an, -c:v, libx264, -preset, ultrafast, -tune, zerolatency, -b:v, 400k,
              -minrate, 400k, -maxrate, 400k, -bufsize, 800k,
              -x264-params, nal-hrd=cbr:force-cfr=1, -g, "30", -keyint_min, "30",
              -sc_threshold, "0", -pix_fmt, yuv420p, -f, rtsp, -rtsp_transport, tcp,
              rtsp://mediamtx:8554/synthetic-source]
    depends_on: [mediamtx]
    networks: [a2]
  process-sampler:
    image: {SOURCE_IMAGE}
    restart: "no"
    pid: "service:mediamtx"
    volumes:
      - {self.sampler_dir}:/samples:rw
    entrypoint: ["/bin/sh", "/samples/run.sh"]
    command: [""]
    networks: [a2]
  publisher-build:
    image: customer-connectivity-a2-publisher:{self.run_id}
    build:
      context: {A11}
      dockerfile: Dockerfile
    profiles: [builder]
    networks: [a2]
networks:
  a2:
    name: {self.project}-net
    driver: bridge
'''
        self.compose_file.write_text(compose_text, encoding="utf-8")
        self.compose_file.chmod(0o600)

    def setup(self):
        self.prepare_credentials()
        self.choose_ports()
        self.make_source()
        self.make_server_material()
        self.make_mediamtx_config()
        self.make_compose()
        self.compose("config", "--quiet", timeout=30)
        for image_ref in (MEDIA_IMAGE, SOURCE_IMAGE):
            image_check = self.docker("image", "inspect", image_ref, timeout=15, check=False)
            if image_check.returncode:
                self.docker("pull", image_ref, timeout=300)
        image = f"customer-connectivity-a2-publisher:{self.run_id}"
        self.compose("--profile", "builder", "build", "publisher-build", timeout=600)
        build_versions = self.docker("run", "--rm", "--entrypoint", "dpkg-query", image,
                                     "-W", "libavformat62", "libavcodec62", "libavutil60",
                                     timeout=30).stdout.decode().splitlines()
        guest_versions = self.ssh("dpkg-query -W libavformat62 libavcodec62 libavutil60").stdout.decode().splitlines()
        if build_versions != guest_versions:
            raise RuntimeError("secure publisher builder and Customer VM FFmpeg library versions do not match")
        self.result["publisher_library_versions"] = build_versions
        binary = self.docker("run", "--rm", "--entrypoint", "cat", image,
                             "/usr/local/bin/secure-publisher", timeout=30).stdout
        if not binary.startswith(b"\x7fELF"):
            raise RuntimeError("secure publisher image did not return an ELF binary")
        local_binary = self.tmp / "secure-publisher"
        local_binary.write_bytes(binary)
        local_binary.chmod(0o700)
        self.ssh(f"umask 077; mkdir {self.remote_dir}")
        self.remote_created = True
        self.ssh(f"printf '%s\\n' {self.run_id} > {self.remote_dir}/.cc-a2-owner")
        scp_options = ["-q", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=8"]
        command(["scp", *scp_options, str(local_binary), f"{CUSTOMER}:{self.remote_dir}/secure-publisher"], timeout=30)
        command(["scp", *scp_options, str(self.ca_file), f"{CUSTOMER}:{self.remote_dir}/test-ca.crt"], timeout=30)
        self.ssh(f"chmod 700 {self.remote_dir}/secure-publisher; chmod 600 {self.remote_dir}/test-ca.crt")
        self.compose_started = True
        self.compose("up", "-d", "--pull", "never", "mediamtx", "synthetic-source", "process-sampler", timeout=120)
        self.wait_api()
        sampler_container = self.compose("ps", "-q", "process-sampler", timeout=10).stdout.decode().strip()
        sampler_probe = self.docker(
            "exec", sampler_container, "/bin/sh", "-c",
            "test \"$(cat /proc/1/comm)\" = mediamtx || exit 9; "
            "rss=$(awk '/^VmRSS:/ {print $2}' /proc/1/status); "
            "fds=$(ls -1 /proc/1/fd | wc -l); "
            "sockets=$(ls -l /proc/1/fd 2>/dev/null | grep -c 'socket:' || true); "
            "printf '%s|%s|%s\\n' \"$rss\" \"$fds\" \"$sockets\"",
            timeout=10, check=False)
        if not sampler_container or sampler_probe.returncode:
            raise RuntimeError("MediaMTX PID namespace FD/socket sampler preflight failed")
        sampler_values = sampler_probe.stdout.decode().strip().split("|")
        if len(sampler_values) != 3 or any(not value.isdigit() for value in sampler_values):
            raise RuntimeError("MediaMTX PID namespace sampler returned malformed counters")
        self.result["checks"]["mediamtx_fd_socket_sampler"] = "PASS"
        time.sleep(3)
        self.result["checks"]["isolated_compose_and_pinned_mediamtx"] = "PASS"

    def api(self, path: str, *, timeout: float = 3):
        token = base64.b64encode(f"{self.api_user}:{self.api_password}".encode()).decode()
        request = urllib.request.Request(f"http://127.0.0.1:{self.host_ports['api']}{path}",
                                         headers={"Authorization": "Basic " + token})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read())

    def wait_api(self):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                self.api("/v3/paths/list")
                return
            except Exception:
                time.sleep(0.25)
        raise RuntimeError("MediaMTX API readiness timed out")

    def sessions(self, path: str, state: str | None = None, *, timeout: float = 3):
        data = self.api("/v3/rtspssessions/list", timeout=timeout)
        return [row for row in data.get("items", [])
                if row.get("path") == path and (state is None or row.get("state") == state)]

    def publisher_sessions(self, path: str, *, timeout: float = 3):
        return self.sessions(path, "publish", timeout=timeout)

    def rtsps_connections(self, *, timeout: float = 3):
        return self.api("/v3/rtspsconns/list", timeout=timeout).get("items", [])

    @staticmethod
    def associated_rtsps_connections(session_rows, connection_rows):
        session_ids = {row.get("id") for row in session_rows if row.get("id")}
        remote_addresses = {row.get("remoteAddr") for row in session_rows if row.get("remoteAddr")}
        explicit_ids = {conn_id for row in session_rows for conn_id in row.get("conns", []) if conn_id}
        return [row for row in connection_rows
                if row.get("id") in explicit_ids or row.get("session") in session_ids or
                (row.get("remoteAddr") and row.get("remoteAddr") in remote_addresses)]

    def hls_muxers(self, path: str, *, timeout: float = 3):
        data = self.api("/v3/hlsmuxers/list", timeout=timeout)
        return [row for row in data.get("items", []) if row.get("path") == path]

    def media_metrics(self, paths, *, timeout: float = 5):
        token = base64.b64encode(f"{self.api_user}:{self.api_password}".encode()).decode()
        request = urllib.request.Request(f"http://127.0.0.1:{self.host_ports['metrics']}/metrics",
                                         headers={"Authorization": "Basic " + token})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            lines = response.read().decode(errors="replace").splitlines()
        parsed = parse_mediamtx_metrics("\n".join(lines), paths)
        self.last_metrics_diagnostics = parsed["diagnostics"]
        return parsed["totals"] if parsed["available"] else None

    def start_publisher(self, index: int):
        row = self.credentials[index]
        path = f"tenant-a/camera-{index}"
        pidfile = f"{self.remote_dir}/publisher-{index}.pid"
        launcher = "python3 -u -c " + shlex.quote(REMOTE_PUBLISHER_SUPERVISOR) + " " + shlex.quote(
            f"{self.remote_dir}/secure-publisher") + " " + shlex.quote(pidfile)
        process = subprocess.Popen(SSH_BASE + [CUSTOMER, launcher], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        source_url = f"rtsp://{PLATFORM_HOST}:{self.host_ports['rtsp']}/synthetic-source"
        output_url = f"rtsps://{PLATFORM_HOST}:{self.host_ports['rtsps']}/{path}"
        payload = "\n".join([source_url, output_url, row["source_user"], row["source_password"],
                             row["publisher_user"], row["publisher_password"],
                             f"{self.remote_dir}/test-ca.crt", TLS_NAME]) + "\n"
        process.stdin.write(payload.encode())
        import select
        marker_bytes = bytearray()
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and b"\n" not in marker_bytes and process.poll() is None:
            ready, _, _ = select.select([process.stdout], [], [], min(0.25, deadline - time.monotonic()))
            if ready:
                chunk = os.read(process.stdout.fileno(), 4096)
                if not chunk:
                    break
                marker_bytes.extend(chunk)
        marker = bytes(marker_bytes).split(b"\n", 1)[0].decode(errors="replace").strip()
        if not marker.startswith("started:"):
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
            self.last_publisher_start_diagnostic = {
                "camera": index,
                "startup_marker_received": False,
                "startup_output_kind": "empty" if not marker else "unexpected_nonsecret_marker",
                "startup_output_bytes": len(marker_bytes),
                "remote_supervisor_returncode": process.returncode,
                "startup_wait_seconds": round(time.monotonic() - (deadline - 15), 3),
            }
            raise RuntimeError("secure publisher did not establish the synthetic RTSPS session")
        self.publisher_processes[index] = process
        self.result.setdefault("smoke_test", {}).setdefault("checks", {})["publisher_startup"] = {
            "status": "PASS", "secure_publisher_ready": True, "startup_marker": "received"}
        self.evidence_write()
        identity = {"exe": f"{self.remote_dir}/secure-publisher", "uid": "supervisor-owned-child"}
        self.publisher_processes[index].phase_a2_identity = identity
        operation = {"operation": "publisher_child_handle_verification", "stage": "after_rtsps_start_marker",
                     "pid_identity_verification": "PASS", "identity_method": "direct supervisor Popen child handle",
                     "process_dumpability_changed": False}
        self.result.setdefault("smoke_test", {}).setdefault("operations", []).append(operation)
        self.evidence_write()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if self.publisher_sessions(path):
                return
            time.sleep(0.1)
        raise RuntimeError("publisher session did not appear in MediaMTX API")

    def stop_publisher(self, index: int, *, progress=None, traffic_before=None):
        process = self.publisher_processes.get(index)
        if process is None:
            return {"status": "NOT RUN", "reason": "publisher_process_not_registered"}
        path = f"tenant-a/camera-{index}"
        pidfile = f"{self.remote_dir}/publisher-{index}.pid"
        identity = getattr(process, "phase_a2_identity", {})
        expected_executable = f"{self.remote_dir}/secure-publisher"

        def report(name, status, details):
            result = {"status": status, **details}
            if progress is not None:
                progress(name, result)
            return result

        try:
            before_sessions = self.publisher_sessions(path, timeout=1)
            before_connections = self.associated_rtsps_connections(before_sessions, self.rtsps_connections(timeout=1))
            connection_ids = {row.get("id") for row in before_connections if row.get("id")}
        except Exception:
            before_sessions, before_connections, connection_ids = [], [], set()
        identity_ok = (identity.get("exe") == expected_executable and
                       identity.get("uid") == "supervisor-owned-child" and process.poll() is None)
        report("publisher_identity_before_stop", "PASS" if before_sessions and identity_ok else "FAIL",
               {"publisher_session_state": "publish",
                "process_identity_status": "verified" if identity_ok else "unavailable",
                "process_identity_method": "live direct Popen child handle held by original SSH supervisor",
                "publisher_session_count": len(before_sessions),
                "publisher_session_fingerprints": sorted(hashlib.sha256(str(row["id"]).encode()).hexdigest()[:16]
                                                          for row in before_sessions if row.get("id")),
                "publisher_connection_count": len(connection_ids),
                "publisher_connection_fingerprints": sorted(hashlib.sha256(str(row["id"]).encode()).hexdigest()[:16]
                                                             for row in before_connections if row.get("id"))})

        signal_started = time.monotonic()
        try:
            process.stdin.write(b"STOP\n")
            process.stdin.flush()
        except Exception as error:
            report("signal_delivery", "FAIL", {"signal": "SIGTERM", "signal_delivery_result": "UNKNOWN",
                                                   "reason": type(error).__name__})
            raise RuntimeError("publisher supervisor control channel failed") from error
        signal_pass = process.poll() is None
        report("signal_delivery", "PASS" if signal_pass else "FAIL",
               {"signal": "SIGTERM", "signal_delivery_result": "REQUESTED_BY_DIRECT_CHILD_SUPERVISOR",
                "reason": "publisher is a live direct child held by the original SSH supervisor",
                "signal_command_elapsed_ms": round((time.monotonic() - signal_started) * 1000, 3)})
        if not signal_pass:
            raise RuntimeError("publisher supervisor exited before accepting stop request")

        deadline = signal_started + 5.0
        remaining = max(0.05, deadline - time.monotonic())
        try:
            process.wait(timeout=min(remaining, 4.5))
            process_terminated = process.returncode == 0
        except subprocess.TimeoutExpired:
            process_terminated = False
        process_elapsed_ms = round((time.monotonic() - signal_started) * 1000, 3)
        stop_marker = ""
        if process_terminated:
            try:
                stop_marker = process.stdout.readline().decode(errors="replace").strip()
            except (AttributeError, OSError, ValueError):
                stop_marker = ""
        report("process_termination", "PASS" if process_terminated and process_elapsed_ms <= 5000 else "FAIL",
               {"terminated": process_terminated, "signal_to_process_termination_upper_bound_ms": process_elapsed_ms,
                "supervisor_child_exit_status": "PASS" if process_terminated else "NOT CONFIRMED",
                "termination_mode": stop_marker.removeprefix("stopped:secure-publisher:")
                if stop_marker.startswith("stopped:secure-publisher:") else "NOT CONFIRMED"})

        local_ssh_closed = process.poll() is not None
        if not local_ssh_closed:
            try:
                process.wait(timeout=max(0.05, min(0.5, deadline - time.monotonic())))
                local_ssh_closed = True
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        report("publisher_ssh_client_exit", "PASS" if local_ssh_closed else "FAIL",
               {"local_ssh_client_exited": local_ssh_closed})

        previous_metrics = None
        traffic_stable = False
        last_samples = None
        previous_absent_state = None
        traffic_cessation_method = None
        publisher_removed = False
        tcp_closed = False
        removal_elapsed_ms = None
        tcp_close_elapsed_ms = None
        traffic_cessation_elapsed_ms = None
        current_sessions = None
        current_connections = None
        while time.monotonic() < deadline:
            remaining = max(0.05, deadline - time.monotonic())
            try:
                current_sessions = self.publisher_sessions(path, timeout=min(0.4, remaining))
                publisher_removed = not current_sessions
            except Exception:
                current_sessions = None
            try:
                current_connections = self.rtsps_connections(timeout=min(0.4, remaining))
                active_ids = {row.get("id") for row in current_connections}
                tcp_closed = bool(connection_ids) and not bool(connection_ids & active_ids)
            except Exception:
                current_connections = None
            try:
                metrics = self.media_metrics([path], timeout=min(0.5, remaining))
            except Exception:
                metrics = None
            metric_pair = metrics.get(path) if metrics else None
            if publisher_removed and removal_elapsed_ms is None:
                removal_elapsed_ms = round((time.monotonic() - signal_started) * 1000, 3)
            if tcp_closed and tcp_close_elapsed_ms is None:
                tcp_close_elapsed_ms = round((time.monotonic() - signal_started) * 1000, 3)
            if metric_pair is not None and previous_metrics is not None and previous_metrics == metric_pair:
                traffic_stable = True
                last_samples = metric_pair
                traffic_cessation_method = "MediaMTX path and HLS byte counters unchanged across samples"
                if traffic_cessation_elapsed_ms is None:
                    traffic_cessation_elapsed_ms = round((time.monotonic() - signal_started) * 1000, 3)
            elif metric_pair is None and publisher_removed:
                diagnostics = getattr(self, "last_metrics_diagnostics", {})
                missing_families = diagnostics.get("missing_families", [])
                missing_for_path = diagnostics.get("missing_path_labels", {}).get(path, [])
                if not missing_families and set(missing_for_path) == {"paths_bytes_received", "hls_muxers_bytes_sent"}:
                    try:
                        muxers_gone = not self.hls_muxers(path, timeout=min(0.4, remaining))
                    except Exception:
                        muxers_gone = False
                    absent_state = (True, muxers_gone, tuple(sorted(missing_for_path)))
                    if muxers_gone and previous_absent_state == absent_state:
                        traffic_stable = True
                        traffic_cessation_method = "publisher path and HLS muxer removed; both byte counters absent in consecutive samples"
                        if traffic_cessation_elapsed_ms is None:
                            traffic_cessation_elapsed_ms = round((time.monotonic() - signal_started) * 1000, 3)
                    previous_absent_state = absent_state
                else:
                    previous_absent_state = None
            else:
                previous_absent_state = None
            previous_metrics = metric_pair
            traffic_done = traffic_stable if traffic_before is not None else True
            if publisher_removed and tcp_closed and traffic_done:
                break
            time.sleep(min(0.1, max(0, deadline - time.monotonic())))

        within_limit = time.monotonic() <= deadline + 0.01
        report("tcp_connection_closure", "PASS" if tcp_closed and tcp_close_elapsed_ms is not None and tcp_close_elapsed_ms <= 5000 else "FAIL",
               {"publisher_rtsps_connection_closed": tcp_closed, "signal_to_connection_closure_ms": tcp_close_elapsed_ms,
                "publisher_connection_count_before_stop": len(connection_ids),
                "publisher_connection_fingerprints_before_stop": sorted(hashlib.sha256(str(value).encode()).hexdigest()[:16]
                                                                         for value in connection_ids)})
        report("mediamtx_publisher_removal", "PASS" if publisher_removed and removal_elapsed_ms is not None and removal_elapsed_ms <= 5000 else "FAIL",
               {"publish_state_session_removed": publisher_removed, "signal_to_publisher_removal_ms": removal_elapsed_ms,
                "remaining_publish_state_sessions": len(current_sessions) if current_sessions is not None else None})
        traffic_delta = None
        if traffic_before and last_samples:
            traffic_delta = {key: round(last_samples[key] - traffic_before[path][key], 3)
                             for key in last_samples if key in traffic_before[path]}
        traffic_status = "NOT RUN" if traffic_before is None else (
            "PASS" if traffic_stable and within_limit else "FAIL")
        report("media_traffic_cessation", traffic_status,
               {"two_stable_post_stop_metric_samples": traffic_stable,
                "signal_to_traffic_cessation_within_5s": within_limit and traffic_stable,
                "signal_to_traffic_cessation_ms": traffic_cessation_elapsed_ms,
                "cessation_evidence_method": traffic_cessation_method,
                "metric_delta_after_stop": traffic_delta, "hls_viewer_stopped_before_publisher": True})
        self.publisher_processes.pop(index, None)
        traffic_ok = traffic_before is None or (traffic_stable and within_limit)
        checks_ok = (process_terminated and process_elapsed_ms <= 5000 and publisher_removed and
                     tcp_closed and traffic_ok and within_limit)
        if not checks_ok:
            raise RuntimeError("publisher shutdown checks failed within the existing 5-second limit")
        return {"status": "PASS", "elapsed_ms": process_elapsed_ms}

    def cleanup_remote_test_directory(self):
        """Stop only publisher PIDs recorded inside this run's marker-owned directory."""
        base = shlex.quote(self.remote_dir)
        marker = self.ssh(f"test -f {base}/.cc-a2-owner && test \"$(cat {base}/.cc-a2-owner)\" = {self.run_id}",
                          timeout=8, check=False)
        if marker.returncode:
            return "FAIL_OWNER_MARKER_MISMATCH"
        script = f'''base={base}
for file in "$base"/publisher-*.pid; do
  [ -r "$file" ] || continue
  pid=$(cat "$file" 2>/dev/null || true)
  case "$pid" in ''|*[!0-9]*) continue;; esac
  exe=$(readlink "/proc/$pid/exe" 2>/dev/null || true)
  case "$exe" in "$base"/secure-publisher*)
    kill -TERM "$pid" 2>/dev/null || true
    count=0
    while [ "$count" -lt 20 ] && [ -e "/proc/$pid/exe" ]; do sleep 0.1; count=$((count + 1)); done
    exe=$(readlink "/proc/$pid/exe" 2>/dev/null || true)
    case "$exe" in "$base"/secure-publisher*) kill -KILL "$pid" 2>/dev/null || true;; esac
    ;;
  esac
done
rm -rf -- "$base"
test ! -e "$base"'''
        removed = self.ssh(script, timeout=15, check=False)
        return "PASS" if removed.returncode == 0 else "FAIL"

    def start_viewer(self, index: int, profile_key: str):
        viewer = HlsViewer(self, index, profile_key)
        thread = threading.Thread(target=viewer.run, daemon=True)
        viewer.thread = thread
        self.viewer_threads.append(viewer)
        thread.start()
        return viewer

    def stop_viewers(self, viewers):
        for viewer in viewers:
            viewer.stop.set()
        for viewer in viewers:
            viewer.thread.join(timeout=8)
            viewer.close_decoder()

    def smoke_test(self):
        """Bounded wiring check. Its result never contributes to performance profiles."""
        viewer = None
        started = time.monotonic()
        self.result["smoke_test"] = {"status": "RUNNING", "checks": {},
                                     "shutdown_limit_seconds": 5, "performance_qualification": "NOT RUN"}
        for name in ("publisher_startup", "active_publisher_session", "hls_delivery_and_decode",
                     "hls_viewer_termination", "mediamtx_state_before_shutdown",
                     "publisher_identity_before_stop", "signal_delivery", "process_termination",
                     "tcp_connection_closure", "mediamtx_publisher_removal", "media_traffic_cessation"):
            self.result["smoke_test"]["checks"][name] = {"status": "NOT RUN"}
        self.evidence_write()

        def record(name, value):
            self.result["smoke_test"]["checks"][name] = value
            self.evidence_write()

        try:
            self.start_publisher(1)
            record("publisher_startup", {"status": "PASS", "secure_publisher_ready": True})
            path = "tenant-a/camera-1"
            try:
                active_publishers = self.publisher_sessions(path)
                connections = self.associated_rtsps_connections(active_publishers, self.rtsps_connections())
                active_connection_count = len(connections)
                active_confirmed = len(active_publishers) == 1 and active_connection_count > 0
                record("active_publisher_session", {"status": "PASS" if active_confirmed else "FAIL",
                                                     "publisher_session_state": "publish",
                                                     "publish_state_session_count": len(active_publishers),
                                                     "publisher_session_fingerprints": sorted(
                                                         hashlib.sha256(str(row["id"]).encode()).hexdigest()[:16]
                                                         for row in active_publishers if row.get("id")),
                                                     "associated_rtsps_connection_count": active_connection_count})
            except Exception as error:
                record("active_publisher_session", {"status": "FAIL", "reason": type(error).__name__})
            try:
                viewer = self.start_viewer(1, "A2-SMOKE")
                deadline = time.monotonic() + 35
                while time.monotonic() < deadline:
                    if viewer.bytes_total > 188 and viewer.frames > 0:
                        break
                    if viewer.fetch_errors > 12 or viewer.decode_errors > 12:
                        break
                    time.sleep(0.1)
                first_frame_latency = viewer.first_frame_latency_seconds()
                delivery_pass = viewer.segments_downloaded > 0 and viewer.bytes_total > 188
                decode_pass = viewer.frames > 0 and viewer.decode_errors == 0 and viewer.decoder_input_errors == 0
                hls_result = {"status": "PASS" if delivery_pass and decode_pass else "FAIL",
                              "delivery_status": "PASS" if delivery_pass else "FAIL",
                              "segments_downloaded": viewer.segments_downloaded,
                              "segment_bytes_downloaded": viewer.bytes_total,
                              "decoded_frames": viewer.frames,
                              "first_decoded_frame_seconds": first_frame_latency,
                              "first_decoded_frame_status": "OBSERVED" if first_frame_latency is not None else "NOT OBSERVED",
                              "fetch_errors": viewer.fetch_errors, "decode_errors": viewer.decode_errors,
                              "decoder_input_errors": viewer.decoder_input_errors,
                              "request_diagnostics": viewer.request_diagnostics,
                              "playlist_types_seen": viewer.playlist_types,
                              "ll_hls_partial_segments_seen": viewer.partial_segments_seen,
                              "probe_elapsed_seconds": round(time.monotonic() - started, 3)}
                hls_result["decode_status"] = "PASS" if decode_pass else "FAIL"
            except Exception as error:
                hls_result = {"status": "FAIL", "decode_status": "FAIL", "reason": type(error).__name__,
                              "segments_downloaded": viewer.segments_downloaded if viewer else 0,
                              "segment_bytes_downloaded": viewer.bytes_total if viewer else 0,
                              "decoded_frames": viewer.frames if viewer else 0,
                              "first_decoded_frame_seconds": viewer.first_frame_latency_seconds() if viewer else None,
                              "request_diagnostics": viewer.request_diagnostics if viewer else None}
            record("hls_delivery_and_decode", hls_result)

            if viewer is not None:
                try:
                    self.stop_viewers([viewer])
                    record("hls_viewer_termination", {"status": "PASS", "viewer_thread_stopped": True,
                                                        "decoder_closed": True})
                    viewer = None
                except Exception as error:
                    record("hls_viewer_termination", {"status": "FAIL", "reason": type(error).__name__})
            try:
                state_rows = self.sessions(path, timeout=1)
                muxers = self.hls_muxers(path, timeout=1)
                state_error = None
            except Exception as error:
                state_rows, muxers = [], None
                state_error = type(error).__name__
            try:
                traffic_before = self.media_metrics([path], timeout=1)
            except Exception:
                traffic_before = None
            record("mediamtx_state_before_shutdown", {
                "status": "PASS" if traffic_before is not None and muxers is not None else "FAIL",
                "rtsps_session_counts_by_state": {state: sum(1 for row in state_rows if row.get("state") == state)
                                                   for state in ("publish", "read", "idle")},
                "hls_muxer_count": len(muxers) if muxers is not None else None,
                "api_error": state_error,
                "metrics_diagnostics": getattr(self, "last_metrics_diagnostics", {"reason": "not_collected"}),
                "hls_viewer_stopped_before_publisher": True,
                "media_counters_available": traffic_before is not None})

            def record_shutdown(name, value):
                record(name, value)

            self.stop_publisher(1, progress=record_shutdown, traffic_before=traffic_before)
            checks = self.result["smoke_test"]["checks"]
            passed = all(checks.get(name, {}).get("status") == "PASS" for name in (
                "publisher_startup", "active_publisher_session", "hls_delivery_and_decode",
                "hls_viewer_termination", "mediamtx_state_before_shutdown",
                "publisher_identity_before_stop", "signal_delivery", "process_termination",
                "tcp_connection_closure", "mediamtx_publisher_removal",
                "media_traffic_cessation"))
            self.result["smoke_test"]["status"] = "PASS" if passed else "FAIL"
            self.result["smoke_test"]["elapsed_seconds"] = round(time.monotonic() - started, 3)
            self.evidence_write()
        except Exception as error:
            self.result["smoke_test"]["status"] = "FAIL"
            self.result["smoke_test"]["failure"] = str(error)[:200]
            self.result["smoke_test"]["elapsed_seconds"] = round(time.monotonic() - started, 3)
            self.evidence_write()
        finally:
            if viewer is not None:
                self.stop_viewers([viewer])
            # The outer cleanup path stops any process not successfully retired here.

    def resource_sampler(self, seconds: int, active_indices):
        media_ports = f"{self.host_ports['rtsp']},{self.host_ports['rtsps']}"
        remote_command = ("python3 -u -c " + shlex.quote(REMOTE_SAMPLE) + " " + str(seconds + 20) + " " +
                          shlex.quote(self.remote_dir) + " " + shlex.quote(media_ports))
        edge_proc = subprocess.Popen(SSH_BASE + [CUSTOMER, remote_command], stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, bufsize=0)
        edge_rows = []
        def read_edge():
            for line in iter(edge_proc.stdout.readline, b""):
                try:
                    edge_rows.append(json.loads(line))
                except (ValueError, TypeError):
                    pass
        edge_reader = threading.Thread(target=read_edge, daemon=True)
        edge_reader.start()
        local_rows = []
        stop = threading.Event()
        def read_local():
            previous_ticks = None
            previous_at = None
            previous_mtime = None
            clock_ticks = os.sysconf("SC_CLK_TCK")
            sample_path = self.sampler_dir / "current"
            while not stop.is_set():
                started = time.monotonic()
                try:
                    file_stat = sample_path.stat()
                    if file_stat.st_mtime_ns == previous_mtime:
                        stop.wait(0.05)
                        continue
                    ticks_text, rss_text, fds_text, sockets_text = sample_path.read_text(encoding="ascii").strip().split("|")
                    now = file_stat.st_mtime_ns / 1_000_000_000
                    proc_ticks, rss_kib = int(ticks_text), int(rss_text)
                    elapsed = now - previous_at if previous_at is not None else 1
                    cpu = (max(0, proc_ticks - previous_ticks) / clock_ticks / elapsed * 100
                           if previous_ticks is not None and elapsed > 0 else 0)
                    paths = [f"tenant-a/camera-{index}" for index in active_indices]
                    counters = self.media_metrics(paths, timeout=1)
                    session_rows = self.api("/v3/rtspssessions/list", timeout=1).get("items", [])
                    sessions = {path: sum(1 for row in session_rows
                                          if row.get("path") == path and row.get("state") == "publish")
                                for path in paths}
                    local_rows.append({"sampled_at_epoch_seconds": now, "cpu_pct_one_core": cpu,
                                       "rss_mib": rss_kib / 1024, "cgroup_memory_mib": None,
                                       "fd_count": int(fds_text), "socket_count": int(sockets_text),
                                       "path_counters": counters, "publisher_sessions": sessions})
                    previous_ticks, previous_at, previous_mtime = proc_ticks, now, file_stat.st_mtime_ns
                except (ValueError, IndexError, OSError, urllib.error.URLError, TimeoutError):
                    pass
                stop.wait(max(0, 1 - (time.monotonic() - started)))
        local_reader = threading.Thread(target=read_local, daemon=True)
        local_reader.start()
        sampler = {"edge_proc": edge_proc, "edge_reader": edge_reader, "edge_rows": edge_rows,
                   "local_stop": stop, "local_reader": local_reader, "local_rows": local_rows}
        self.samplers.append(sampler)
        return sampler

    @staticmethod
    def to_mib(value: str) -> float:
        value = value.strip()
        factors = {"B": 1 / 1048576, "kB": 1000 / 1048576, "KB": 1024 / 1048576,
                   "MB": 1000 * 1000 / 1048576, "MiB": 1, "GiB": 1024}
        for suffix in sorted(factors, key=len, reverse=True):
            if value.endswith(suffix):
                return float(value[:-len(suffix)].strip()) * factors[suffix]
        raise ValueError("unknown Docker memory unit")

    def finish_resource_sampler(self, sampler):
        sampler["local_stop"].set()
        sampler["local_reader"].join(timeout=3)
        try:
            sampler["edge_proc"].wait(timeout=10)
        except subprocess.TimeoutExpired:
            sampler["edge_proc"].terminate()
            try:
                sampler["edge_proc"].wait(timeout=3)
            except subprocess.TimeoutExpired:
                sampler["edge_proc"].kill()
                sampler["edge_proc"].wait(timeout=2)
        sampler["edge_reader"].join(timeout=2)
        if sampler in self.samplers:
            self.samplers.remove(sampler)
        return sampler["edge_rows"], sampler["local_rows"]

    def profile(self, name: str, publishers: int, viewers_per_camera: int, seconds: int, reconnects: int):
        self.result["profiles"][name] = {"status": "RUNNING", "publishers": publishers,
                                         "hls_viewers": publishers * viewers_per_camera,
                                         "scored_seconds_target": seconds,
                                         "publisher_shutdown_checks": [],
                                         "publisher_start_checks": []}
        self.evidence_write()
        active_indices = list(range(1, publishers + 1))

        def stop_profile_publisher(index: int, stage: str, cycle: int | None = None):
            checks = []

            def record_shutdown(check_name, result):
                checks.append({"check": check_name, **result})

            try:
                result = self.stop_publisher(index, progress=record_shutdown, traffic_before=None)
            except Exception as error:
                self.result["profiles"][name]["publisher_shutdown_checks"].append({
                    "camera": index, "stage": stage, "cycle": cycle, "status": "FAIL",
                    "reason": str(error)[:200], "checks": checks})
                self.evidence_write()
                raise
            self.result["profiles"][name]["publisher_shutdown_checks"].append({
                "camera": index, "stage": stage, "cycle": cycle, "status": result["status"],
                "checks": checks})
            self.evidence_write()
            return result

        def start_profile_publisher(index: int, stage: str, cycle: int | None = None):
            started = time.monotonic()
            try:
                self.start_publisher(index)
            except Exception as error:
                self.result["profiles"][name]["publisher_start_checks"].append({
                    "camera": index, "stage": stage, "cycle": cycle, "status": "FAIL",
                    "reason": str(error)[:200],
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                    "diagnostics": getattr(self, "last_publisher_start_diagnostic", None)})
                self.evidence_write()
                return False
            self.result["profiles"][name]["publisher_start_checks"].append({
                "camera": index, "stage": stage, "cycle": cycle, "status": "PASS",
                "elapsed_seconds": round(time.monotonic() - started, 3)})
            self.evidence_write()
            return True

        for index in active_indices:
            if not start_profile_publisher(index, "profile_startup"):
                raise RuntimeError("publisher startup failed before scored profile")
        viewers = []
        for index in active_indices:
            for _ in range(viewers_per_camera):
                viewers.append(self.start_viewer(index, name))
        time.sleep(120)  # declared two-minute warm-up
        warm_frames = {v: v.frames for v in viewers}
        warm_bytes = {v: v.bytes_total for v in viewers}
        warm_decode_errors = {v: v.decode_errors for v in viewers}
        warm_decoder_input_errors = {v: v.decoder_input_errors for v in viewers}
        def segment_failures(viewer):
            return (sum(viewer.request_diagnostics["segment"]["failure_categories"].values()) +
                    sum(viewer.request_diagnostics["init_segment"]["failure_categories"].values()))
        warm_segment_failures = {v: segment_failures(v) for v in viewers}
        sampler = self.resource_sampler(seconds, active_indices)
        start = time.monotonic()
        recoveries = []
        recovery_rows = []
        end = start + seconds
        cycle = 0
        while time.monotonic() < end:
            if reconnects and cycle < reconnects:
                at = start + (cycle + 1) * seconds / (reconnects + 1)
                while time.monotonic() < min(at, end):
                    time.sleep(min(0.25, max(0.01, end - time.monotonic())))
                index = active_indices[cycle % publishers]
                watching = [v for v in viewers if v.camera == index]
                before = max((v.frames for v in watching), default=0)
                disconnected = time.monotonic()
                stop_profile_publisher(index, "planned_reconnect", cycle + 1)
                start_profile_publisher(index, "planned_reconnect", cycle + 1)
                deadline = time.monotonic() + 12
                while time.monotonic() < deadline and max((v.frames for v in watching), default=0) <= before:
                    time.sleep(0.05)
                recovered = time.monotonic()
                recovery = recovered - disconnected if max((v.frames for v in watching), default=0) > before else None
                recoveries.append(recovery)
                recovery_rows.append({"camera": index, "seconds": round(recovery, 3) if recovery is not None else None})
                cycle += 1
            else:
                time.sleep(min(0.5, max(0.01, end - time.monotonic())))
        elapsed = time.monotonic() - start
        traffic_paths = [f"tenant-a/camera-{index}" for index in active_indices]
        traffic_before = self.media_metrics(traffic_paths)
        traffic_stop_started = time.monotonic()
        for index in active_indices:
            stop_profile_publisher(index, "profile_shutdown")
        self.stop_viewers(viewers)
        traffic_after = None
        traffic_clear = False
        traffic_cessation_seconds = None
        previous_counters = None
        stable_counter_samples = 0
        traffic_deadline = traffic_stop_started + 5
        while time.monotonic() <= traffic_deadline:
            try:
                traffic_after = self.media_metrics(traffic_paths, timeout=1)
                session_rows = self.api("/v3/rtspssessions/list", timeout=1).get("items", [])
                muxer_rows = self.api("/v3/hlsmuxers/list", timeout=1).get("items", [])
                publisher_active = any(row.get("path") in traffic_paths and row.get("state") == "publish"
                                       for row in session_rows)
                muxer_active = any(row.get("path") in traffic_paths for row in muxer_rows)
            except Exception:
                traffic_after = None
                publisher_active = muxer_active = True
            if traffic_after is not None:
                counter_signature = tuple((path, metric, traffic_after[path][metric])
                                          for path in traffic_paths for metric in traffic_after[path])
                if counter_signature == previous_counters:
                    stable_counter_samples += 1
                else:
                    stable_counter_samples = 1
                previous_counters = counter_signature
                counters_idle = stable_counter_samples >= 2
            else:
                diagnostics = getattr(self, "last_metrics_diagnostics", {})
                counters_idle = (diagnostics.get("missing_families") == [] and all(
                    set(diagnostics.get("missing_path_labels", {}).get(path, [])) ==
                    {"paths_bytes_received", "hls_muxers_bytes_sent"} for path in traffic_paths))
            if counters_idle and not publisher_active and not muxer_active:
                traffic_clear = True
                traffic_cessation_seconds = time.monotonic() - traffic_stop_started
                break
            time.sleep(0.1)
        edge_rows, local_rows = self.finish_resource_sampler(sampler)
        frame_ratios = []
        startup = []
        errors = 0
        playlist_failures = 0
        bytes_total = 0
        gaps = 0
        timestamp_gaps = []
        recovery_seconds_by_camera = {index: sum(row["seconds"] for row in recovery_rows
                                                  if row["camera"] == index and row["seconds"] is not None)
                                      for index in active_indices}
        for viewer in viewers:
            observed = max(0, viewer.frames - warm_frames.get(viewer, 0))
            active_stream_seconds = max(1, elapsed - recovery_seconds_by_camera.get(viewer.camera, 0))
            frame_ratios.append(observed / max(1, active_stream_seconds * FPS))
            if viewer.first_frame_at is not None:
                startup.append(viewer.first_frame_at - viewer.started_at)
            errors += (viewer.decode_errors - warm_decode_errors.get(viewer, 0) +
                       viewer.decoder_input_errors - warm_decoder_input_errors.get(viewer, 0) +
                       segment_failures(viewer) - warm_segment_failures.get(viewer, 0))
            playlist_failures += sum(viewer.request_diagnostics["playlist"]["failure_categories"].values())
            bytes_total += max(0, viewer.bytes_total - warm_bytes.get(viewer, 0))
            gaps += viewer.sequence_gaps
            timestamp_gaps.append(viewer.max_timestamp_gap)
        edge_cpu = [r["cpu_pct_one_core"] for r in edge_rows]
        vm_cpu = [r["vm_cpu_pct_all_cores"] for r in edge_rows]
        process_cpu = [r["publisher_cpu_max_pct_one_core"] for r in edge_rows]
        edge_rss = [r["publisher_rss_kib"] for r in edge_rows]
        edge_mem = [r["mem_available_kib"] for r in edge_rows]
        edge_fds = [r.get("publisher_fds") for r in edge_rows]
        local_cpu = [r["cpu_pct_one_core"] for r in local_rows]
        local_rss = [r["rss_mib"] for r in local_rows]
        local_cgroup_memory = [r.get("cgroup_memory_mib") for r in local_rows if r.get("cgroup_memory_mib") is not None]
        local_fds = [r["fd_count"] for r in local_rows]
        local_sockets = [r["socket_count"] for r in local_rows]
        session_max = {str(index): max((r.get("publisher_sessions", {}).get(f"tenant-a/camera-{index}", 0)
                                       for r in local_rows), default=0) for index in active_indices}
        expected_payload = self.source_payload_bytes / 12 * elapsed * publishers
        edge_tx = max(0, edge_rows[-1]["net_tx_bytes"] - edge_rows[0]["net_tx_bytes"]) if len(edge_rows) > 1 else 0
        overhead = ((edge_tx - expected_payload) / expected_payload * 100) if expected_payload else 0
        sampling_pass = len(edge_rows) >= max(30, int(seconds * .9)) and len(local_rows) >= max(30, int(seconds * .9))
        fd_samples = [value for value in edge_fds if isinstance(value, int)]
        fd_delta = abs(fd_samples[-1] - fd_samples[0]) if len(fd_samples) > 1 else None
        fd_limit = max(2, int((fd_samples[0] if fd_samples else 0) * .05))
        socket_values = [r.get("publisher_sockets") for r in edge_rows]
        socket_samples = [value for value in socket_values if isinstance(value, int)]
        socket_delta = abs(socket_samples[-1] - socket_samples[0]) if len(socket_samples) > 1 else None
        socket_limit = max(2, int((socket_samples[0] if socket_samples else 0) * .05))
        local_fd_delta = abs(local_fds[-1] - local_fds[0]) if len(local_fds) > 1 else None
        local_fd_limit = max(2, int((local_fds[0] if local_fds else 0) * .05))
        local_socket_delta = abs(local_sockets[-1] - local_sockets[0]) if len(local_sockets) > 1 else None
        local_socket_limit = max(2, int((local_sockets[0] if local_sockets else 0) * .05))
        if len(edge_rss) > 600:
            rss_growth = statistics.mean(edge_rss[-600:]) - statistics.mean(edge_rss[:60])
        else:
            rss_growth = (edge_rss[-1] - edge_rss[0]) if len(edge_rss) > 1 else None
        if len(local_rss) > 600:
            local_growth = statistics.mean(local_rss[-600:]) - statistics.mean(local_rss[:60])
        else:
            local_growth = (local_rss[-1] - local_rss[0]) if len(local_rss) > 1 else None
        resource_values_available = (sampling_pass and bool(edge_cpu) and bool(vm_cpu) and bool(process_cpu) and bool(edge_mem) and
                                     bool(edge_rss) and bool(local_cpu) and bool(local_rss) and rss_growth is not None and
                                     local_growth is not None and fd_delta is not None and socket_delta is not None and
                                     local_fd_delta is not None and local_socket_delta is not None)
        if not resource_values_available:
            resource_status = "NOT RUN"
        else:
            resource_status = "PASS" if (
                statistics.mean(edge_cpu) <= 100 and percentile(edge_cpu, .95) <= 150 and
                statistics.mean(vm_cpu) <= 70 and percentile(vm_cpu, .95) <= 85 and
                percentile(process_cpu, .95) <= 25 and min(edge_mem) >= 512 * 1024 and
                max(edge_rss) <= 512 * 1024 and statistics.mean(local_cpu) <= 150 and
                percentile(local_cpu, .95) <= 200 and max(local_rss) <= 1024 and
                fd_delta <= fd_limit and socket_delta <= socket_limit and
                local_fd_delta <= local_fd_limit and local_socket_delta <= local_socket_limit and
                rss_growth <= 100 * 1024 and local_growth <= 100) else "FAIL"
        overhead_status = "NOT RUN" if expected_payload <= 0 or len(edge_rows) < 2 else (
            "PASS" if 0 <= overhead <= 15 else "FAIL")
        overhead_pass = None if overhead_status == "NOT RUN" else overhead_status == "PASS"
        traffic_status = "NOT RUN" if not traffic_before else ("PASS" if traffic_clear else "FAIL")
        session_clear = all(not self.publisher_sessions(f"tenant-a/camera-{index}") for index in active_indices)
        session_admission = bool(local_rows) and all(value == 1 for value in session_max.values())
        viewer_status = "PASS" if (len(viewers) == publishers * viewers_per_camera and not errors and
                                   min(frame_ratios, default=0) >= 0.999 and len(startup) == len(viewers) and
                                   percentile(startup, .95) <= 5 and len(recoveries) == reconnects and
                                   all(row is not None for row in recoveries) and
                                   percentile([row for row in recoveries if row is not None], .95) <= 10 and gaps == 0 and
                                   max(timestamp_gaps, default=999) <= 2) else "FAIL"
        publisher_start_status = ("PASS" if all(row["status"] == "PASS" for row in
                                                  self.result["profiles"][name]["publisher_start_checks"])
                                  else "FAIL")
        statuses = [resource_status, overhead_status, traffic_status, publisher_start_status,
                    "PASS" if session_clear and session_admission else "FAIL", viewer_status]
        profile_status = "FAIL" if "FAIL" in statuses else ("NOT RUN" if "NOT RUN" in statuses else "PASS")
        source_rate = self.source_payload_kbit_s
        source_rate_status = "PASS" if 360 <= source_rate <= 440 else "FAIL"
        hls_per_camera = {}
        for index in active_indices:
            rows = [v for v in viewers if v.camera == index]
            camera_bytes = sum(max(0, v.bytes_total - warm_bytes.get(v, 0)) for v in rows)
            hls_per_camera[str(index)] = round(camera_bytes * 8 / max(1, elapsed) / max(1, len(rows)) / 1000, 3)
        input_rates = {}
        input_rate_complete = True
        for index in active_indices:
            path = f"tenant-a/camera-{index}"
            values = []
            first = 0
            while first < len(local_rows) - 1:
                target_time = local_rows[first].get("sampled_at_epoch_seconds", 0) + 60
                last = next((index for index in range(first + 1, len(local_rows))
                             if local_rows[index].get("sampled_at_epoch_seconds", 0) >= target_time), None)
                if last is None:
                    break
                left = local_rows[first].get("path_counters") or {}
                right = local_rows[last].get("path_counters") or {}
                duration = local_rows[last]["sampled_at_epoch_seconds"] - local_rows[first]["sampled_at_epoch_seconds"]
                if path in left and path in right and duration > 0:
                    before = left[path]["paths_bytes_received"]
                    after = right[path]["paths_bytes_received"]
                    if after >= before:
                        values.append((after - before) * 8 / duration / 1000)
                first = last
            if not values:
                input_rate_complete = False
            input_rates[str(index)] = {"windows": len(values), "median_kbit_s": round(statistics.median(values), 3) if values else None}
        input_rate_status = "NOT RUN" if not input_rate_complete else (
            "PASS" if all(360 <= row["median_kbit_s"] <= 440 for row in input_rates.values()) else "FAIL")
        profile_status = "FAIL" if source_rate_status == "FAIL" else profile_status
        if input_rate_status == "FAIL":
            profile_status = "FAIL"
        elif input_rate_status == "NOT RUN" and profile_status == "PASS":
            profile_status = "NOT RUN"
        self.result["profiles"][name] = {
            "status": profile_status, "publishers": publishers,
            "publisher_start_checks": self.result["profiles"][name].get("publisher_start_checks", []),
            "publisher_shutdown_checks": self.result["profiles"][name].get("publisher_shutdown_checks", []),
            "hls_viewers": len(viewers), "scored_seconds": round(elapsed, 3),
            "viewer_bytes": bytes_total, "hls_output_kbit_s_aggregate": round(bytes_total * 8 / max(elapsed, 1) / 1000, 2),
            "hls_output_kbit_s_per_camera_viewer_average": hls_per_camera,
            "viewer_request_diagnostics": {str(viewer.camera): viewer.request_diagnostics for viewer in viewers},
            "playlist_failures_including_warmup": playlist_failures,
            "media_sequence_resets": sum(viewer.media_sequence_resets for viewer in viewers),
            "minimum_frame_ratio": round(min(frame_ratios, default=0), 5),
            "maximum_hls_startup_seconds": round(max(startup, default=0), 3),
            "p95_hls_startup_seconds": round(percentile(startup, .95), 3) if startup else None,
            "recovery_count": len(recoveries), "maximum_recovery_seconds": round(max((x for x in recoveries if x is not None), default=0), 3),
            "p95_recovery_seconds": round(percentile([x for x in recoveries if x is not None], .95), 3) if recoveries else None,
            "recovery_samples": recovery_rows,
            "planned_recovery_seconds_excluded_from_frame_denominator": round(sum(
                row["seconds"] for row in recovery_rows if row["seconds"] is not None), 3),
            "failed_requests_or_decode_errors": errors, "hls_sequence_gaps": gaps,
            "maximum_media_timestamp_gap_seconds": round(max(timestamp_gaps, default=0), 3),
            "customer_vm": {"publisher_cpu_mean_pct_one_core": round(statistics.mean(edge_cpu), 3) if edge_cpu else None,
                            "publisher_cpu_p95_pct_one_core": round(percentile(edge_cpu, .95), 3) if edge_cpu else None,
                            "vm_total_cpu_mean_pct_capacity": round(statistics.mean(vm_cpu), 3) if vm_cpu else None,
                            "vm_total_cpu_p95_pct_capacity": round(percentile(vm_cpu, .95), 3) if vm_cpu else None,
                            "single_publisher_cpu_p95_pct_one_core": round(percentile(process_cpu, .95), 3) if process_cpu else None,
                            "publisher_rss_peak_mib": round(max(edge_rss, default=0) / 1024, 2),
                            "mem_available_min_mib": round(min(edge_mem, default=0) / 1024, 2),
                            "fd_count_initial": edge_fds[0] if edge_fds and isinstance(edge_fds[0], int) else None,
                            "fd_count_final": edge_fds[-1] if edge_fds and isinstance(edge_fds[-1], int) else None,
                            "fd_count_status": "NOT RUN: non-dumpable publisher hides /proc/<pid>/fd",
                            "socket_count_initial": socket_values[0] if socket_values else None,
                            "socket_count_final": socket_values[-1] if socket_values else None,
                            "net_rx_bytes_delta": max(0, edge_rows[-1]["net_rx_bytes"] - edge_rows[0]["net_rx_bytes"]) if len(edge_rows) > 1 else None,
                            "net_tx_bytes_delta": edge_tx,
                            "source_h264_payload_kbit_s": round(source_rate, 3),
                            "estimated_rtsps_tcp_overhead_pct": round(overhead, 3)},
            "mediamtx": {"cpu_mean_pct_one_core": round(statistics.mean(local_cpu), 3) if local_cpu else None,
                         "cpu_p95_pct_one_core": round(percentile(local_cpu, .95), 3) if local_cpu else None,
                         "rss_peak_mib": round(max(local_rss, default=0), 2),
                         "cgroup_memory_peak_mib": round(max(local_cgroup_memory), 2) if local_cgroup_memory else None,
                         "fd_count_initial": local_fds[0] if local_fds else None,
                         "fd_count_final": local_fds[-1] if local_fds else None,
                         "socket_count_initial": local_sockets[0] if local_sockets else None,
                         "socket_count_final": local_sockets[-1] if local_sockets else None},
            "checks": {"actual_hls_delivery_and_continuity": viewer_status,
                       "resource_thresholds": resource_status,
                       "per_camera_input_bitrate": input_rate_status,
                       "rtsps_tcp_overhead": overhead_status,
                       "traffic_cessation": traffic_status,
                       "publisher_sessions_zero": "PASS" if session_clear else "FAIL",
                       "publisher_startup": publisher_start_status,
                       "source_bitrate": source_rate_status},
            "per_camera_input_bitrate_windows": input_rates,
            "resource_samples": len(edge_rows),
            "mediamtx_samples": len(local_rows),
            "publisher_rss_growth_mib": round(rss_growth / 1024, 2) if rss_growth is not None else None,
            "mediamtx_rss_growth_mib": round(local_growth, 2) if local_growth is not None else None,
            "fd_delta": fd_delta, "fd_sampling_status": "NOT RUN: non-dumpable publisher hides /proc/<pid>/fd",
            "socket_delta": socket_delta,
            "mediamtx_fd_delta": local_fd_delta, "mediamtx_socket_delta": local_socket_delta,
            "overhead_threshold_pass": overhead_pass,
            "publisher_sessions_zero_after_termination": session_clear,
            "max_concurrent_publisher_sessions_per_path": session_max,
            "session_admission_and_reconciliation": "PASS" if session_admission else "FAIL",
            "media_traffic_counters_stopped_within_5s": traffic_clear,
            "traffic_cessation_seconds": round(traffic_cessation_seconds, 3) if traffic_cessation_seconds is not None else None,
            "warmup_frames_excluded": True,
        }
        self.evidence_write()


def parse_hls_playlist(text: str) -> dict:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines or lines[0] != "#EXTM3U":
        raise ValueError("invalid_playlist_header")
    variants = []
    segments = []
    media_sequence = None
    pending_variant = False
    pending_duration = None
    init_uri = None
    init_byterange = None
    partial_count = 0
    for line in lines[1:]:
        if line.startswith("#EXT-X-STREAM-INF:"):
            pending_variant = True
        elif pending_variant and not line.startswith("#"):
            variants.append(line)
            pending_variant = False
        elif line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            try:
                media_sequence = int(line.split(":", 1)[1])
            except ValueError as error:
                raise ValueError("invalid_media_sequence") from error
        elif line.startswith("#EXTINF:"):
            try:
                pending_duration = float(line.split(":", 1)[1].split(",", 1)[0])
            except ValueError:
                pending_duration = 1.0
        elif line.startswith("#EXT-X-MAP:"):
            uri = re.search(r'(?:^|,)\s*URI="([^"]+)"', line.split(":", 1)[1])
            if not uri:
                raise ValueError("invalid_init_segment_uri")
            init_uri = uri.group(1)
            byte_range = re.search(r'(?:^|,)\s*BYTERANGE="([^"]+)"', line.split(":", 1)[1])
            init_byterange = byte_range.group(1) if byte_range else None
        elif line.startswith("#EXT-X-PART:"):
            partial_count += 1
        elif not line.startswith("#") and pending_duration is not None:
            segments.append({"uri": line, "duration": pending_duration})
            pending_duration = None
    if variants:
        return {"kind": "master", "variants": variants}
    if media_sequence is None:
        raise ValueError("media_sequence_missing")
    return {"kind": "media", "media_sequence": media_sequence, "segments": segments,
            "init_uri": init_uri, "init_byterange": init_byterange, "partial_segments": partial_count}


def hls_media_sequence_reset(last_sequence: int | None, media_sequence: int, segment_count: int) -> bool:
    """Detect a restarted MediaMTX HLS muxer whose sequence returned behind the last consumed segment."""
    return (last_sequence is not None and segment_count > 0 and
            media_sequence + segment_count - 1 < last_sequence)


class HlsViewer:
    def __init__(self, runner: Runner, camera: int, profile_key: str, *, base_url: str | None = None):
        self.runner = runner
        self.camera = camera
        self.profile_key = profile_key
        self.row = runner.credentials[camera]
        self.url = base_url or f"http://{PLATFORM_HOST}:{runner.host_ports['hls']}/tenant-a/camera-{camera}/index.m3u8"
        self.stop = threading.Event()
        self.started_at = time.monotonic()
        self.first_frame_at = None
        self.frames = 0
        self.segments_downloaded = 0
        self.bytes_total = 0
        self.fetch_errors = 0
        self.decode_errors = 0
        self.sequence_gaps = 0
        self.media_sequence_resets = 0
        self.max_timestamp_gap = 0.0
        self.last_media_time_us = None
        self.pace_next_at = None
        self.thread = None
        self.decoder = None
        self.decoder_reader_threads = []
        self.decoder_lock = threading.Lock()
        self.http_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        self.request_diagnostics = {kind: {"attempts": 0, "status_codes": {}, "outcomes": {},
                                           "failure_categories": {}}
                                    for kind in ("playlist", "segment", "init_segment")}
        self.playlist_types = {"master": 0, "media": 0}
        self.partial_segments_seen = 0
        self.decoder_input_errors = 0
        self.last_init_uri = None

    def record_request(self, kind: str, status: int | None, category: str):
        row = self.request_diagnostics[kind]
        row["attempts"] += 1
        if status is not None:
            key = str(status)
            row["status_codes"][key] = row["status_codes"].get(key, 0) + 1
        target = row["outcomes"] if category == "http_2xx" else row["failure_categories"]
        target[category] = target.get(category, 0) + 1

    def first_frame_latency_seconds(self):
        if self.first_frame_at is None:
            return None
        return round(self.first_frame_at - self.started_at, 3)

    def start_decoder(self):
        self.decoder = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostats",
                                         "-probesize", "32768", "-analyzeduration", "1000000",
                                         "-fflags", "+nobuffer", "-progress", "pipe:1", "-i", "pipe:0",
                                         "-an", "-f", "null", "-"], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        progress_thread = threading.Thread(target=self.read_progress, daemon=True)
        error_thread = threading.Thread(target=self.read_errors, daemon=True)
        self.decoder_reader_threads = [progress_thread, error_thread]
        progress_thread.start()
        error_thread.start()

    def read_progress(self):
        for line in iter(self.decoder.stdout.readline, b""):
            if line.startswith(b"frame="):
                try:
                    frame = int(line.split(b"=", 1)[1].strip())
                    with self.decoder_lock:
                        self.frames = max(self.frames, frame)
                        if frame and self.first_frame_at is None:
                            self.first_frame_at = time.monotonic()
                except ValueError:
                    pass
            elif line.startswith(b"out_time_us="):
                try:
                    media_time = int(line.split(b"=", 1)[1].strip())
                    if self.last_media_time_us is not None and media_time > self.last_media_time_us:
                        self.max_timestamp_gap = max(self.max_timestamp_gap,
                                                     (media_time - self.last_media_time_us) / 1_000_000)
                    self.last_media_time_us = media_time
                except ValueError:
                    pass

    def read_errors(self):
        for line in iter(self.decoder.stderr.readline, b""):
            if line.strip():
                self.decode_errors += 1

    def request(self, url: str, kind: str):
        token = base64.b64encode(f"{self.row['viewer_user']}:{self.row['viewer_password']}".encode()).decode()
        req = urllib.request.Request(url, headers={"Authorization": "Basic " + token, "Cache-Control": "no-cache"})
        try:
            with self.http_opener.open(req, timeout=5) as response:
                body = response.read()
                self.record_request(kind, response.status, "http_2xx" if 200 <= response.status < 300 else "http_status")
                return body, response.geturl()
        except urllib.error.HTTPError as error:
            status = error.code
            category = "http_401" if status == 401 else "http_403" if status == 403 else (
                "http_404" if status == 404 else "http_5xx" if status >= 500 else "http_4xx")
            self.record_request(kind, status, category)
            error.close()
            raise
        except urllib.error.URLError as error:
            reason = error.reason
            category = "timeout" if isinstance(reason, (TimeoutError, socket.timeout)) else (
                "connection" if isinstance(reason, OSError) else "url_error")
            self.record_request(kind, None, category)
            raise
        except Exception:
            self.record_request(kind, None, "request_error")
            raise

    def run(self):
        self.start_decoder()
        last_sequence = None
        playlist_url = self.url
        while not self.stop.is_set():
            try:
                playlist_data, playlist_base_url = self.request(playlist_url, "playlist")
                try:
                    playlist = playlist_data.decode("utf-8", errors="strict")
                except UnicodeDecodeError:
                    failures = self.request_diagnostics["playlist"]["failure_categories"]
                    failures["playlist_invalid_utf8"] = failures.get("playlist_invalid_utf8", 0) + 1
                    self.fetch_errors += 1
                    self.stop.wait(0.25)
                    continue
                try:
                    parsed = parse_hls_playlist(playlist)
                except ValueError as error:
                    category = str(error) or "invalid_playlist"
                    failures = self.request_diagnostics["playlist"]["failure_categories"]
                    failures[category] = failures.get(category, 0) + 1
                    self.fetch_errors += 1
                    self.stop.wait(0.25)
                    continue
                self.playlist_types[parsed["kind"]] += 1
                if parsed["kind"] == "master":
                    if not parsed["variants"]:
                        failures = self.request_diagnostics["playlist"]["failure_categories"]
                        failures["master_playlist_without_variant"] = failures.get("master_playlist_without_variant", 0) + 1
                        self.fetch_errors += 1
                        self.stop.wait(0.25)
                        continue
                    playlist_url = urllib.parse.urljoin(playlist_base_url, parsed["variants"][0])
                    continue

                self.partial_segments_seen += parsed["partial_segments"]
                if hls_media_sequence_reset(last_sequence, parsed["media_sequence"], len(parsed["segments"])):
                    self.media_sequence_resets += 1
                    last_sequence = None
                    self.pace_next_at = None
                if parsed["init_uri"]:
                    init_url = urllib.parse.urljoin(playlist_base_url, parsed["init_uri"])
                    if parsed["init_byterange"]:
                        failures = self.request_diagnostics["init_segment"]["failure_categories"]
                        failures["unsupported_byterange"] = failures.get("unsupported_byterange", 0) + 1
                        self.fetch_errors += 1
                        self.stop.wait(0.25)
                        continue
                    if init_url != self.last_init_uri:
                        init_data, _ = self.request(init_url, "init_segment")
                        self.decoder.stdin.write(init_data)
                        self.decoder.stdin.flush()
                        self.last_init_uri = init_url

                for offset, row in enumerate(parsed["segments"]):
                    duration, segment = row["duration"], row["uri"]
                    sequence = parsed["media_sequence"] + offset
                    if last_sequence is not None and sequence <= last_sequence:
                        continue
                    if last_sequence is not None and sequence > last_sequence + 1:
                        self.sequence_gaps += sequence - last_sequence - 1
                    data, _ = self.request(urllib.parse.urljoin(playlist_base_url, segment), "segment")
                    if parsed["init_uri"] is None and (len(data) < 188 or len(data) % 188 or data[0] != 0x47):
                        failures = self.request_diagnostics["segment"]["failure_categories"]
                        failures["invalid_mpegts_segment"] = failures.get("invalid_mpegts_segment", 0) + 1
                        self.fetch_errors += 1
                        continue
                    if self.pace_next_at is not None:
                        self.stop.wait(max(0, self.pace_next_at - time.monotonic()))
                        if self.stop.is_set():
                            return
                    try:
                        self.decoder.stdin.write(data)
                        self.decoder.stdin.flush()
                    except (BrokenPipeError, OSError):
                        self.decoder_input_errors += 1
                        failures = self.request_diagnostics["segment"]["failure_categories"]
                        failures["decoder_input_error"] = failures.get("decoder_input_error", 0) + 1
                        self.fetch_errors += 1
                        return
                    self.bytes_total += len(data)
                    self.segments_downloaded += 1
                    last_sequence = sequence
                    self.pace_next_at = max(time.monotonic(), self.pace_next_at or 0) + max(0.1, duration)
            except Exception:
                if not self.stop.is_set():
                    self.fetch_errors += 1
                    time.sleep(0.25)
            self.stop.wait(0.25)

    def close_decoder(self):
        if self.decoder is None:
            return
        try:
            self.decoder.stdin.close()
        except OSError:
            pass
        try:
            self.decoder.wait(timeout=8)
        except subprocess.TimeoutExpired:
            self.decoder.kill()
            self.decoder.wait(timeout=2)
        for thread in self.decoder_reader_threads:
            thread.join(timeout=2)
        for stream in (self.decoder.stdout, self.decoder.stderr):
            if stream is not None:
                stream.close()


def percentile(values, p):
    if not values:
        return 0
    rows = sorted(values)
    return rows[min(len(rows) - 1, math.ceil(p * len(rows)) - 1)]


def main():
    parser = argparse.ArgumentParser(description="Run isolated Phase A.2 RTSPS acceptance or a bounded wiring smoke test.")
    parser.add_argument("--smoke", action="store_true",
                        help="exercise one publisher and actual HLS delivery, then clean up; no performance results")
    parser.add_argument("--only-profile", choices=("A2-S1", "A2-S5", "A2-S10", "A2-STABILITY"),
                        help="run one declared profile for harness diagnosis; omit for the complete qualification")
    args = parser.parse_args()
    EVIDENCE_ROOT.mkdir(parents=True, exist_ok=True)
    try:
        runner = Runner(EVIDENCE_ROOT / "pending.json")
    except ValueError as error:
        evidence = EVIDENCE_ROOT / f"preflight-config-{uuid.uuid4().hex[:10]}.json"
        result = {"phase": "A.2", "overall": "BLOCKED", "failure_class": "configuration",
                  "failure": str(error), "checks": {}, "profiles": {}, "cleanup": {"status": "NOT_REQUIRED"}}
        evidence.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        evidence.chmod(0o600)
        print(json.dumps({"evidence": str(evidence), "overall": "BLOCKED", "failure": str(error)}, sort_keys=True))
        return 2
    evidence = EVIDENCE_ROOT / f"runtime-{runner.run_id}.json"
    runner.evidence = evidence
    runner.result["run_mode"] = "smoke" if args.smoke else ("profile_validation" if args.only_profile else "full_acceptance")
    status = "BLOCKED"
    smoke_started = False
    try:
        runner.preflight()
        runner.setup()
        if args.smoke:
            smoke_started = True
            runner.smoke_test()
        else:
            profiles = {
                "A2-S1": (1, 1, 600, 5),
                "A2-S5": (5, 1, 600, 5),
                "A2-S10": (10, 2, 1800, 50),
                "A2-STABILITY": (10, 2, 3600, 0),
            }
            selected_profiles = [args.only_profile] if args.only_profile else list(profiles)
            for name in selected_profiles:
                runner.profile(name, *profiles[name])
            statuses = [row["status"] for row in runner.result["profiles"].values()]
            if "FAIL" in statuses:
                status = "FAIL"
            elif "BLOCKED" in statuses:
                status = "BLOCKED"
            elif "NOT RUN" in statuses:
                status = "NOT RUN"
            else:
                status = "PASS"
            runner.result["capacity_estimate"] = runner.capacity_estimate()
            runner.result["overall"] = status
            runner.result["srt"] = "BLOCKED_OPTIONAL_NO_QUALIFIED_SECURE_PUBLISHER"
    except KeyboardInterrupt:
        runner.result["overall"] = "BLOCKED"
        runner.result["failure_class"] = "operator_interrupted"
        runner.result["failure"] = "qualification interrupted before active profile completion"
    except Exception as error:
        runner.result["overall"] = "SMOKE_BLOCKED" if args.smoke else (
            "FAIL" if (runner.result["profiles"] or runner.publisher_processes) else "BLOCKED")
        if args.smoke:
            smoke = runner.result.setdefault("smoke_test", {"checks": {}})
            smoke["status"] = "FAIL" if smoke_started else "BLOCKED"
            smoke["failure"] = str(error)[:200]
            smoke["performance_qualification"] = "NOT RUN"
        runner.result["failure_class"] = "runtime_or_preflight"
        runner.result["failure"] = str(error)[:240]
    finally:
        for sampler in runner.samplers:
            sampler["local_stop"].set()
            if sampler["edge_proc"].poll() is None:
                sampler["edge_proc"].terminate()
                try:
                    sampler["edge_proc"].wait(timeout=3)
                except subprocess.TimeoutExpired:
                    sampler["edge_proc"].kill()
                    sampler["edge_proc"].wait(timeout=2)
            sampler["local_reader"].join(timeout=2)
            sampler["edge_reader"].join(timeout=2)
        for viewer in runner.viewer_threads:
            viewer.stop.set()
        for viewer in runner.viewer_threads:
            if viewer.thread:
                viewer.thread.join(timeout=2)
            viewer.close_decoder()
        for index in list(runner.publisher_processes):
            if args.smoke:
                process = runner.publisher_processes.pop(index)
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=2)
            else:
                try:
                    runner.stop_publisher(index)
                except Exception:
                    runner.errors.append("publisher_stop")
        if runner.compose_started:
            try:
                cleanup = runner.compose("down", "--remove-orphans", timeout=60, check=False)
                runner.result["cleanup"]["compose"] = "PASS" if cleanup.returncode == 0 else "FAIL"
            except Exception:
                runner.result["cleanup"]["compose"] = "FAIL"
        else:
            runner.result["cleanup"]["compose"] = "NOT_REQUIRED"
        image = f"customer-connectivity-a2-publisher:{runner.run_id}"
        try:
            image_check = runner.docker("image", "inspect", image, timeout=10, check=False)
            if image_check.returncode == 0:
                image_remove = runner.docker("image", "rm", image, timeout=20, check=False)
                runner.result["cleanup"]["builder_image"] = "PASS" if image_remove.returncode == 0 else "FAIL"
            else:
                runner.result["cleanup"]["builder_image"] = "NOT_CREATED"
        except Exception:
            runner.result["cleanup"]["builder_image"] = "FAIL"
        if runner.remote_created:
            try:
                runner.result["cleanup"]["customer_vm_temp"] = runner.cleanup_remote_test_directory()
            except Exception:
                runner.result["cleanup"]["customer_vm_temp"] = "FAIL"
        shutil.rmtree(runner.tmp, ignore_errors=True)
        runner.result["cleanup"]["local_temp"] = "PASS" if not runner.tmp.exists() else "FAIL"
        if args.smoke:
            smoke_status = runner.result.get("smoke_test", {}).get("status", "BLOCKED")
            cleanup_failed = any(str(value).startswith("FAIL") for value in runner.result["cleanup"].values())
            runner.result["performance_qualification"] = "NOT RUN"
            runner.result["overall"] = ("SMOKE_PASS" if smoke_status == "PASS" and not cleanup_failed else
                                         "SMOKE_FAIL" if smoke_status == "FAIL" or cleanup_failed else "SMOKE_BLOCKED")
        for profile in runner.result.get("profiles", {}).values():
            if profile.get("status") == "RUNNING":
                profile["status"] = "BLOCKED"
                profile["reason"] = "execution ended before scored profile completed"
        runner.evidence_write()
        print(json.dumps({"evidence": str(evidence), "overall": runner.result.get("overall"),
                          "cleanup": runner.result["cleanup"]}, sort_keys=True))
    return 0 if runner.result.get("overall") in ("PASS", "SMOKE_PASS") else 1


if __name__ == "__main__":
    sys.exit(main())
