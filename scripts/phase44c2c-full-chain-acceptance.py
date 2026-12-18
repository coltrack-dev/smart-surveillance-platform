#!/usr/bin/env python3
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import textwrap
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Thread
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
IMAGE = os.environ.get('PHASE44C2C_STREAM_SERVICE_IMAGE', 'phase44c2c/stream-service:edge-acceptance')
PROJECT = 'phase44c2c-full-chain-' + str(os.getpid())
SUBNET = '10.254.65.0/24'
GATEWAY = '10.254.65.1'
ISSUER = 'http://phase44c2b-acceptance.invalid/realms/streaming'
CLIENT_ID = 'phase44c2b-prometheus'
DIR = Path('/tmp/phase44c2c-full-chain-' + str(os.getpid()))
RESULTS = {}
KEEP_ON_FAILURE = False
CURRENT_TEST_STAGE = 'startup'
CURRENT_HTTP_REQUEST = None


def set_test_stage(name):
    global CURRENT_TEST_STAGE
    CURRENT_TEST_STAGE = name
    print(json.dumps({'event':'test_stage','stage':name}), flush=True)


def report_http_request(url, method='GET'):
    global CURRENT_HTTP_REQUEST
    CURRENT_HTTP_REQUEST = {'method':method,'path':urllib.parse.urlsplit(url).path}
    print(json.dumps({'event':'test_request','stage':CURRENT_TEST_STAGE,
                      **CURRENT_HTTP_REQUEST}), flush=True)


def read_prefix_then_reset(url, prefix_bytes):
    """Read a small response prefix, then send TCP RST to terminate the client."""
    parsed=urllib.parse.urlsplit(url)
    port_number=parsed.port or (443 if parsed.scheme=='https' else 80)
    request_path=urllib.parse.urlunsplit(('', '', parsed.path, parsed.query, ''))
    report_http_request(url)
    conn=socket.create_connection((parsed.hostname,port_number),timeout=12)
    conn.settimeout(12)
    conn.sendall((f'GET {request_path} HTTP/1.1\r\nHost: {parsed.netloc}\r\n'
                  'Connection: close\r\n\r\n').encode())
    header=bytearray()
    while not header.endswith(b'\r\n\r\n'):
        part=conn.recv(1)
        if not part: raise RuntimeError('disconnect request ended before HTTP headers')
        header.extend(part)
        if len(header)>65536: raise RuntimeError('disconnect response headers exceeded limit')
    status_line=bytes(header).split(b'\r\n',1)[0].decode('ascii','replace')
    try: status=int(status_line.split()[1])
    except (IndexError,ValueError): raise RuntimeError('disconnect response has invalid HTTP status') from None
    body=bytearray()
    while len(body)<prefix_bytes:
        part=conn.recv(prefix_bytes-len(body))
        if not part: break
        body.extend(part)
    conn.setsockopt(socket.SOL_SOCKET,socket.SO_LINGER,struct.pack('ii',1,0))
    conn.close()
    return status,len(body)


def run(args, *, input_text=None, check=True, capture=True, env=None, timeout=120):
    p = subprocess.run(args, cwd=ROOT, input=input_text, text=True, capture_output=capture,
                       env=env, timeout=timeout)
    if check and p.returncode:
        raise RuntimeError('command failed: ' + Path(args[0]).name + ' exit=' + str(p.returncode))
    return p


def compose(*args, check=True, timeout=120):
    return run(['docker','compose','-p',PROJECT,'--env-file',str(DIR/'acceptance.env'),'-f',str(DIR/'compose.yml'),*args], check=check, timeout=timeout)


def health(service, timeout=180):
    name = f'{PROJECT}-{service}-1'
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        p = run(['docker','inspect','--format','{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}',name], check=False)
        status = p.stdout.strip() if p.returncode == 0 else 'starting'
        if status == 'healthy' or (service in ('hls-origin','edge-collector') and status == 'running'):
            return status
        if status in ('unhealthy','exited','dead'):
            raise RuntimeError(service + ' did not become healthy')
        time.sleep(1)
    raise RuntimeError(service + ' readiness timeout')


def capture_failure_diagnostics():
    """Save project-scoped container state and redacted logs before teardown."""
    diagnostics = {'project': PROJECT, 'stage':CURRENT_TEST_STAGE,
                   'last_http_request':CURRENT_HTTP_REQUEST,'containers': {}}
    secrets_to_redact = []
    try:
        saved = json.loads((DIR/'state.json').read_text())
        secrets_to_redact = [str(value) for key, value in saved.items()
                             if any(word in key.lower() for word in ('password','secret','token','credential'))
                             and isinstance(value, str) and value]
    except Exception:
        pass
    for service in ('postgres','redis','hls-origin','stream-a','stream-b','camera-gateway',
                    'edge-collector','nginx-edge','prometheus','grafana'):
        name = f'{PROJECT}-{service}-1'
        item = {}
        inspect = run(['docker','inspect','--format','{{json .State}}',name],check=False)
        item['inspect_exit_status'] = inspect.returncode
        if inspect.returncode == 0:
            try:
                state = json.loads(inspect.stdout)
                health_state = state.get('Health', {})
                item['state'] = {key: state.get(key) for key in ('Status','ExitCode','Error','StartedAt','FinishedAt','Restarting')}
                item['health'] = {'status':health_state.get('Status'),
                                  'failing_streak':health_state.get('FailingStreak'),
                                  'recent_checks':[{'exit_code':x.get('ExitCode'),'output':x.get('Output','')[:500]}
                                                   for x in health_state.get('Log',[])[-5:]]}
            except Exception:
                item['state'] = 'unparseable'
        logs = run(['docker','logs','--tail','120',name],check=False)
        item['logs_exit_status'] = logs.returncode
        lines = (logs.stdout+'\n'+logs.stderr).splitlines()
        sanitized=[]
        for line in lines[-120:]:
            for secret in secrets_to_redact:
                line=line.replace(secret,'[REDACTED]')
            line=re.sub(r'(?i)(token|password|secret|credential)([=: ]+)[^ ,;]+',r'\1\2[REDACTED]',line)
            line=re.sub(r'(?i)([?&]token=)[^& ]+',r'\1[REDACTED]',line)
            sanitized.append(line[:2000])
        item['logs'] = sanitized
        diagnostics['containers'][service] = item
    target=DIR/'failure-diagnostics.json'
    target.write_text(json.dumps(diagnostics,indent=2)+'\n')
    target.chmod(0o600)
    return str(target)


def port(service, target):
    value = compose('port',service,str(target)).stdout.strip().splitlines()[-1]
    hostport = value.rsplit(':',1)[1]
    return int(hostport)


def http(url, *, method='GET', body=None, headers=None, auth=None, timeout=8, expected=None):
    data = None if body is None else (body if isinstance(body,bytes) else json.dumps(body).encode())
    hs = dict(headers or {})
    if body is not None and not isinstance(body,bytes): hs.setdefault('Content-Type','application/json')
    if auth:
        raw = (auth[0] + ':' + auth[1]).encode()
        hs['Authorization'] = 'Basic ' + base64.b64encode(raw).decode()
    req = urllib.request.Request(url, data=data, headers=hs, method=method)
    report_http_request(url, method)
    try:
        with urllib.request.urlopen(req,timeout=timeout) as resp:
            payload = resp.read()
            status = resp.status
    except urllib.error.HTTPError as e:
        payload = e.read()
        status = e.code
    except Exception as e:
        raise RuntimeError('HTTP transport failed for ' + urllib.parse.urlsplit(url).path) from None
    if expected is not None and status not in expected:
        raise RuntimeError('unexpected HTTP status ' + str(status) + ' for ' + urllib.parse.urlsplit(url).path)
    return status,payload


def json_http(url, **kwargs):
    status, payload = http(url, **kwargs)
    try: return status, json.loads(payload)
    except Exception: raise RuntimeError('invalid JSON response for ' + urllib.parse.urlsplit(url).path) from None


def b64u(value):
    return base64.urlsafe_b64encode(value).rstrip(b'=').decode()


def make_oidc_files():
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    private = rsa.generate_private_key(public_exponent=65537,key_size=2048)
    pub = private.public_key().public_numbers()
    kid = 'phase44c2b-synthetic-key'
    jwks = {'keys':[{'kty':'RSA','use':'sig','alg':'RS256','kid':kid,'n':b64u(pub.n.to_bytes((pub.n.bit_length()+7)//8,'big')),'e':b64u(pub.e.to_bytes((pub.e.bit_length()+7)//8,'big'))}]}
    now = int(time.time())
    claims = {'iss':ISSUER,'sub':'prometheus-scraper','aud':'streaming-api','iat':now,'exp':now+43200}
    header = {'alg':'RS256','typ':'JWT','kid':kid}
    content = b64u(json.dumps(header,separators=(',',':')).encode())+'.'+b64u(json.dumps(claims,separators=(',',':')).encode())
    signature = private.sign(content.encode(),padding.PKCS1v15(),hashes.SHA256())
    (DIR/'jwks.json').write_text(json.dumps(jwks))
    (DIR/'access-token.json').write_text(json.dumps({'access_token':content+'.'+b64u(signature),'token_type':'Bearer','expires_in':3600,'scope':'metrics'}))
    (DIR/'jwks.json').chmod(0o600); (DIR/'access-token.json').chmod(0o600)


OIDC_CODE = r'''import base64,json,sys
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
root=Path(sys.argv[1]); client=sys.argv[2]; secret=sys.argv[3]
class H(BaseHTTPRequestHandler):
 def log_message(self,*a): pass
 def do_GET(self):
  if self.path!='/jwks': self.send_error(404); return
  b=(root/'jwks.json').read_bytes(); self.send_response(200); self.send_header('Content-Type','application/json'); self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b)
 def do_POST(self):
  raw=self.rfile.read(int(self.headers.get('Content-Length','0'))).decode(errors='ignore')
  basic=self.headers.get('Authorization','').removeprefix('Basic ')
  try: pair=base64.b64decode(basic).decode().split(':',1)
  except Exception: pair=[]
  fields=dict(x.split('=',1) for x in raw.split('&') if '=' in x)
  cid=pair[0] if len(pair)==2 else fields.get('client_id','')
  sec=pair[1] if len(pair)==2 else fields.get('client_secret','')
  if self.path!='/token' or cid!=client or sec!=secret: self.send_error(401); return
  b=(root/'access-token.json').read_bytes(); self.send_response(200); self.send_header('Content-Type','application/json'); self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b)
ThreadingHTTPServer((sys.argv[4],int(sys.argv[5])),H).serve_forever()
'''


def setup_files():
    if DIR.exists(): raise RuntimeError('acceptance state path already exists; refusing to overwrite')
    DIR.mkdir(mode=0o700)
    (DIR/'pg-init').mkdir(mode=0o700)
    (DIR/'hls').mkdir(mode=0o700)
    app_pw = secrets.token_urlsafe(40)
    redis_monitor_pw = secrets.token_urlsafe(40)
    prom_client_secret = secrets.token_urlsafe(40)
    db_pw = secrets.token_urlsafe(40)
    grafana_pw = secrets.token_urlsafe(40)
    redis_admin_pw = secrets.token_urlsafe(40)
    redis_acl = ROOT/'scripts/generate-streaming-redis-acl.py'
    envfile = DIR/'redis.env'
    envfile.write_text('PLAYBACK_RATE_LIMIT_REDIS_PASSWORD='+app_pw+'\nSTREAMING_REDIS_MONITOR_PASSWORD='+redis_monitor_pw+'\n')
    envfile.chmod(0o600)
    run(['python3',str(redis_acl),str(envfile),str(DIR/'redis.acl'),str(DIR/'exporter-passwords.json')])
    (DIR/'redis.acl').chmod(0o600)
    with (DIR/'redis.acl').open('a') as f:
        f.write('user acceptance_admin on #'+hashlib.sha256(redis_admin_pw.encode()).hexdigest()+' ~* +@all\n')
    (DIR/'redis.acl').chmod(0o444)
    role_sql = 'CREATE ROLE identity_runtime NOLOGIN;\nCREATE ROLE stream_runtime NOLOGIN;\nCREATE SCHEMA identity;\nCREATE TABLE identity.flyway_identity_schema_history(id integer);\n'
    (DIR/'pg-init'/'00_roles.sql').write_text(role_sql)
    for filename in ['V1__identity_foundation.sql','V2__organization_management.sql','V3__tenant_quota_foundation.sql','V4__restricted_runtime_read_functions.sql','V5__remove_runtime_migration_metadata_access.sql','V6__viewer_quota_lookup.sql']:
        shutil.copyfile(ROOT/'services/identity-service/src/main/resources/db/migration'/filename,DIR/'pg-init'/('10_'+filename))
    for p in (DIR/'pg-init').iterdir(): p.chmod(0o644)
    (DIR/'pg-init').chmod(0o755)
    (DIR/'hls').chmod(0o755)

    tenant_a, tenant_b = str(uuid.uuid4()), str(uuid.uuid4())
    camera_a, camera_b = str(uuid.uuid4()), str(uuid.uuid4())
    broadcast_a, broadcast_b = str(uuid.uuid4()), str(uuid.uuid4())
    public_a, public_b = str(uuid.uuid4()), str(uuid.uuid4())
    user_a, user_b = str(uuid.uuid4()), str(uuid.uuid4())
    state = {'tenant_a':tenant_a,'tenant_b':tenant_b,'camera_a':camera_a,'camera_b':camera_b,
             'broadcast_a':broadcast_a,'broadcast_b':broadcast_b,'public_a':public_a,'public_b':public_b,
             'user_a':user_a,'user_b':user_b,'app_password':app_pw,'redis_admin_password':redis_admin_pw,
             'redis_password':app_pw,'redis_monitor_password':redis_monitor_pw,'db_password':db_pw,
             'grafana_password':grafana_pw,'prom_client_secret':prom_client_secret}
    # Keep the disconnect fixture below the Stream Service media-segment cap (8 MiB).
    state['large_segment_size']=4*1024*1024
    (DIR/'state.json').write_text(json.dumps(state)); (DIR/'state.json').chmod(0o600)
    segment = bytes((i*31+7)%256 for i in range(65536))
    large_segment = b'L' * state['large_segment_size']
    for tenant,camera in [(tenant_a,camera_a),(tenant_b,camera_b)]:
        path=DIR/'hls'/tenant/camera; path.mkdir(parents=True,mode=0o755)
        (path/'index.m3u8').write_text('#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:4\n#EXTINF:4.0,\nsegment_0001.ts\n#EXT-X-ENDLIST\n')
        (path/'segment_0001.ts').write_bytes(segment)
        (path/'large_segment.ts').write_bytes(large_segment)
        (path/'index.m3u8').chmod(0o644); (path/'segment_0001.ts').chmod(0o644); (path/'large_segment.ts').chmod(0o644)
    make_oidc_files()
    token_json=(DIR/'access-token.json').read_text()
    jwks_json=(DIR/'jwks.json').read_text()
    nginx_conf=(
        'pid /tmp/nginx.pid;\nevents {}\nhttp { access_log off; error_log /dev/null crit; server { listen 8080; root /usr/share/nginx/html; '
        + "location = /token { default_type application/json; return 200 '" + token_json + "'; } "
        + "location = /jwks { default_type application/json; return 200 '" + jwks_json + "'; } "
        + 'location / { try_files $uri =404; } } }\n'
    )
    (DIR/'hls'/'nginx.conf').write_text(nginx_conf)

    edge_nginx = r'''pid /tmp/nginx.pid;
events {}
http {
 access_log off;
 error_log /dev/null emerg;
 map $uri $streaming_delivery_media_kind { default ""; ~*\.m3u8$ playlist; ~*\.(?:ts|m4s|mp4|m4v|aac|mp3)$ segment; ~^/broadcast-play/ other; }
 map $uri $streaming_delivery_rate { default 0; ~large_segment 64k; }
 log_format streaming_delivery escape=json '{"uri":"$uri","tenant_id":"$upstream_http_x_streaming_tenant_id","camera_id":"$upstream_http_x_streaming_camera_id","media_kind":"$streaming_delivery_media_kind","method":"$request_method","status":$status,"body_bytes_sent":$body_bytes_sent,"request_completion":"$request_completion"}';
 server {
  listen 8080;
  location ^~ /broadcast-play/ {
   proxy_pass http://camera-gateway:8080;
   proxy_buffering off;
   proxy_request_buffering off;
   proxy_force_ranges on;
   limit_rate $streaming_delivery_rate;
   proxy_hide_header X-Streaming-Tenant-ID;
   proxy_hide_header X-Streaming-Camera-ID;
   access_log /var/log/nginx/streaming-delivery.jsonl streaming_delivery;
  }
  location = /healthz { return 200; }
  location / { return 404; }
 }
}
'''
    (DIR/'edge-nginx.conf').write_text(edge_nginx)
    (DIR/'edge-nginx.conf').chmod(0o644)
    (DIR/'streaming-delivery.jsonl').write_text('')
    (DIR/'streaming-delivery.jsonl').chmod(0o640)

    datasource = '''apiVersion: 1\ndatasources:\n  - name: Prometheus\n    uid: prometheus\n    type: prometheus\n    access: proxy\n    url: http://prometheus:9090\n    isDefault: true\n    editable: false\n'''
    (DIR/'datasource.yml').write_text(datasource)
    prom = f'''global:\n  scrape_interval: 2s\n  scrape_timeout: 1s\n  evaluation_interval: 2s\nscrape_configs:\n  - job_name: stream-service\n    metrics_path: /actuator/prometheus\n    scrape_interval: 2s\n    oauth2:\n      client_id: {CLIENT_ID}\n      client_secret: {prom_client_secret}\n      token_url: http://hls-origin:8080/token\n    static_configs:\n      - targets: [stream-a:8094, stream-b:8094]\n'''
    (DIR/'prometheus.yml').write_text(prom)
    prom += '  - job_name: edge-delivery\n    static_configs:\n      - targets: [edge-collector:9127]\n'
    (DIR/'prometheus.yml').write_text(prom)
    for p in [DIR/'datasource.yml',DIR/'prometheus.yml',DIR/'hls'/'nginx.conf']: p.chmod(0o644)
    internal_secret=base64.b64encode(secrets.token_bytes(32)).decode()
    env = {
      'DIR':str(DIR),'ROOT':str(ROOT),'POSTGRES_PASSWORD_TEST':db_pw,'REDIS_TEST_PASSWORD':app_pw,
      'GRAFANA_TEST_PASSWORD':grafana_pw,'PROM_CLIENT_SECRET':prom_client_secret,
      'STREAMING_INTERNAL_JWT_SECRET':internal_secret,
      'BROADCAST_PLAYBACK_SECRET':secrets.token_urlsafe(48),
      'BROADCAST_MANAGEMENT_TOKEN':secrets.token_urlsafe(48),
      'STREAMING_MEDIA_READ_USER':'acceptance-reader','STREAMING_MEDIA_READ_PASSWORD':secrets.token_urlsafe(40),
      'STREAMING_APP_IMAGE':IMAGE,
    }
    envlines=''.join(k+'='+v+'\n' for k,v in env.items())
    (DIR/'acceptance.env').write_text(envlines); (DIR/'acceptance.env').chmod(0o600)
    compose_yaml = f'''name: {PROJECT}\nservices:\n  postgres:\n    image: postgres:16.13-alpine\n    environment:\n      POSTGRES_DB: phase44c2b\n      POSTGRES_USER: postgres\n      POSTGRES_PASSWORD: ${{POSTGRES_PASSWORD_TEST}}\n    volumes:\n      - {DIR}/pg-init:/docker-entrypoint-initdb.d:ro\n    healthcheck:\n      test: [CMD-SHELL, pg_isready -U postgres -d phase44c2b]\n      interval: 2s\n      timeout: 2s\n      retries: 60\n    networks: [acceptance]\n  redis:\n    image: redis:8.12.0-alpine3.23\n    command: [redis-server, --aclfile, /run/secrets/redis.acl, --save, "", --appendonly, "no", --maxmemory, 64mb, --maxmemory-policy, noeviction]\n    environment:\n      REDIS_TEST_PASSWORD: ${{REDIS_TEST_PASSWORD}}\n    volumes:\n      - {DIR}/redis.acl:/run/secrets/redis.acl:ro\n    healthcheck:\n      test: [CMD-SHELL, 'REDISCLI_AUTH=$$REDIS_TEST_PASSWORD redis-cli --user default ping | grep -q PONG']\n      interval: 2s\n      timeout: 2s\n      retries: 60\n    networks: [acceptance]\n  hls-origin:\n    image: nginx:1.28.0-alpine\n    user: "101:101"\n    read_only: true\n    cap_drop: [ALL]\n    security_opt: [no-new-privileges:true]\n    tmpfs: ["/tmp:rw,noexec,nosuid,size=8m", "/var/cache/nginx:rw,noexec,nosuid,size=8m,uid=101,gid=101"]\n    volumes:\n      - {DIR}/hls:/usr/share/nginx/html:ro\n      - {DIR}/hls/nginx.conf:/etc/nginx/nginx.conf:ro\n    networks: [acceptance]\n  stream-a:\n    image: ${{STREAMING_APP_IMAGE}}\n    environment: &stream_env\n      SPRING_APPLICATION_NAME: stream-service\n      MANAGEMENT_ENDPOINT_HEALTH_PROBES_ENABLED: "true"\n      SPRING_DATASOURCE_URL: jdbc:postgresql://postgres:5432/phase44c2b\n      SPRING_DATASOURCE_USERNAME: postgres\n      SPRING_DATASOURCE_PASSWORD: ${{POSTGRES_PASSWORD_TEST}}\n      SPRING_FLYWAY_URL: jdbc:postgresql://postgres:5432/phase44c2b\n      SPRING_FLYWAY_USER: postgres\n      SPRING_FLYWAY_PASSWORD: ${{POSTGRES_PASSWORD_TEST}}\n      SPRING_DATA_REDIS_HOST: redis\n      SPRING_DATA_REDIS_PORT: "6379"\n      SPRING_DATA_REDIS_PASSWORD: ${{REDIS_TEST_PASSWORD}}\n      SPRING_KAFKA_LISTENER_AUTO_STARTUP: "false"\n      SPRING_KAFKA_BOOTSTRAP_SERVERS: 127.0.0.1:1\n      STREAM_INGEST_AGENT_ENABLED: "false"\n      STREAM_INGEST_AGENT_INTERNAL_HLS_BASE_URL: http://hls-origin:8080\n      STREAM_INGEST_AGENT_URL: http://127.0.0.1:1\n      CAMERA_SERVICE_URL: http://127.0.0.1:1\n      BROADCAST_PLAYBACK_SECRET: ${{BROADCAST_PLAYBACK_SECRET}}\n      BROADCAST_MANAGEMENT_TOKEN: ${{BROADCAST_MANAGEMENT_TOKEN}}\n      BROADCAST_PLAYBACK_TTL: PT5M\n      BROADCAST_VIEWER_SESSION_TTL: PT5M\n      BROADCAST_VIEWER_SESSION_CLEANUP_INTERVAL: "1000"\n      STREAMING_MEDIA_READ_USER: ${{STREAMING_MEDIA_READ_USER}}\n      STREAMING_MEDIA_READ_PASSWORD: ${{STREAMING_MEDIA_READ_PASSWORD}}\n      STREAMING_MEDIA_CREDENTIALS_MODE: internal\n      STREAMING_MEDIAMTX_AUTH_METHOD: internal\n      APP_SECURITY_MODE: oidc\n      APP_SECURITY_OIDC_ISSUER_URI: {ISSUER}\n      APP_SECURITY_OIDC_JWK_SET_URI: http://hls-origin:8080/jwks\n      APP_SECURITY_OIDC_AUDIENCE: streaming-api\n      STREAMING_INTERNAL_JWT_SECRET: ${{STREAMING_INTERNAL_JWT_SECRET}}\n      IDENTITY_QUOTAS_DEFAULT_PLAN: FREE\n      STREAMING_PLAYBACK_TELEMETRY_MAX_ENTITIES: "128"\n      STREAMING_PLAYBACK_TELEMETRY_MAX_ACTIVE_SESSIONS: "10000"\n      STREAMING_PLAYBACK_TELEMETRY_INACTIVITY_TTL: PT10S\n      STREAMING_PLAYBACK_TELEMETRY_ENTITY_IDLE_TTL: PT2S\n      STREAMING_PLAYBACK_TELEMETRY_REFRESH_INTERVAL: PT1S\n      JAVA_OPTS: -XX:ActiveProcessorCount=2 -XX:MaxRAMPercentage=45\n    ports:\n      - target: 8094\n        published: "0"\n        host_ip: 127.0.0.1\n    depends_on:\n      postgres: {{condition: service_healthy}}\n      redis: {{condition: service_healthy}}\n      hls-origin: {{condition: service_started}}\n    healthcheck:\n      test: [CMD, curl, --fail, --silent, http://localhost:8094/actuator/health/readiness]\n      interval: 3s\n      timeout: 3s\n      retries: 60\n      start_period: 60s\n    cpus: 1.0\n    mem_limit: 1g\n    networks: [acceptance]\n  stream-b:\n    image: ${{STREAMING_APP_IMAGE}}\n    environment: *stream_env\n    ports:\n      - target: 8094\n        published: "0"\n        host_ip: 127.0.0.1\n    depends_on:\n      stream-a: {{condition: service_healthy}}\n    healthcheck:\n      test: [CMD, curl, --fail, --silent, http://localhost:8094/actuator/health/readiness]\n      interval: 3s\n      timeout: 3s\n      retries: 60\n      start_period: 60s\n    cpus: 1.0\n    mem_limit: 1g\n    networks: [acceptance]\n  prometheus:\n    image: prom/prometheus@sha256:1f0f50f06acaceb0f5670d2c8a658a599affe7b0d8e78b898c1035653849a702\n    command: [--config.file=/etc/prometheus/prometheus.yml, --storage.tsdb.path=/prometheus, --storage.tsdb.retention.time=2h, --web.listen-address=0.0.0.0:9090]\n    read_only: true\n    cap_drop: [ALL]\n    security_opt: [no-new-privileges:true]\n    tmpfs: ["/tmp:rw,noexec,nosuid,size=16m", "/prometheus:rw,noexec,nosuid,size=128m,uid=65534,gid=65534"]\n    volumes:\n      - {DIR}/prometheus.yml:/etc/prometheus/prometheus.yml:ro\n    ports:\n      - target: 9090\n        published: "0"\n        host_ip: 127.0.0.1\n    networks: [acceptance]\n  grafana:\n    image: grafana/grafana:11.5.2@sha256:8b37a2f028f164ce7b9889e1765b9d6ee23fec80f871d156fbf436d6198d32b7\n    user: "472:472"\n    read_only: true\n    cap_drop: [ALL]\n    security_opt: [no-new-privileges:true]\n    tmpfs: ["/tmp:rw,noexec,nosuid,size=16m", "/var/lib/grafana:rw,noexec,nosuid,size=64m"]\n    environment:\n      GF_SECURITY_ADMIN_USER: admin\n      GF_SECURITY_ADMIN_PASSWORD: ${{GRAFANA_TEST_PASSWORD}}\n      GF_AUTH_ANONYMOUS_ENABLED: "false"\n      GF_USERS_ALLOW_SIGN_UP: "false"\n      GF_PATHS_PROVISIONING: /etc/grafana/provisioning\n      GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH: /var/lib/grafana/dashboards/overview/platform-overview.json\n      GF_PLUGINS_PREINSTALL_DISABLED: "true"\n      GF_PLUGINS_PLUGIN_ADMIN_ENABLED: "false"\n      GF_ANALYTICS_REPORTING_ENABLED: "false"\n      GF_ANALYTICS_CHECK_FOR_UPDATES: "false"\n      GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES: "false"\n    volumes:\n      - {ROOT}/deploy/monitoring/grafana/provisioning/dashboards:/etc/grafana/provisioning/dashboards:ro\n      - {ROOT}/deploy/monitoring/grafana/dashboards:/var/lib/grafana/dashboards:ro\n      - {DIR}/datasource.yml:/etc/grafana/provisioning/datasources/prometheus.yml:ro\n    ports:\n      - target: 3000\n        published: "0"\n        host_ip: 127.0.0.1\n    healthcheck:\n      test: [CMD, wget, --quiet, --spider, http://localhost:3000/api/health]\n      interval: 3s\n      timeout: 3s\n      retries: 60\n    networks: [acceptance]\nnetworks:\n  acceptance:\n    name: {PROJECT}_acceptance\n    ipam:\n      config:\n        - subnet: {SUBNET}\n          gateway: {GATEWAY}\n'''
    gateway_and_edge = f'''  camera-gateway:
    image: surveillance/camera-gateway:streaming
    environment:
      APP_SECURITY_MODE: oidc
      MANAGEMENT_ENDPOINT_HEALTH_PROBES_ENABLED: "true"
      MANAGEMENT_ENDPOINT_HEALTH_SHOW_DETAILS: never
      SERVER_FORWARD_HEADERS_STRATEGY: none
      STREAMING_INTERNAL_JWT_SECRET: {internal_secret}
      STREAMING_TRUSTED_PROXY_CIDRS: ""
      SPRING_DATA_REDIS_HOST: redis
      SPRING_DATA_REDIS_PORT: "6379"
      SPRING_DATA_REDIS_PASSWORD: {app_pw}
      APP_SECURITY_OIDC_ISSUER_URI: {ISSUER}
      APP_SECURITY_OIDC_JWK_SET_URI: http://hls-origin:8080/jwks
      APP_SECURITY_OIDC_AUDIENCE: streaming-api
      STREAM_SERVICE_URL: http://stream-a:8094
      CAMERA_SERVICE_URL: http://127.0.0.1:1
      IDENTITY_SERVICE_URL: http://127.0.0.1:1
      MEDIAMTX_HLS_URL: http://127.0.0.1:1
      WEBSOCKET_SERVICE_URL: ws://127.0.0.1:1
      JAVA_OPTS: -XX:ActiveProcessorCount=2 -Xms96m -Xmx384m
    ports:
      - target: 8080
        published: "0"
        host_ip: 127.0.0.1
    depends_on:
      stream-a: {{condition: service_healthy}}
      redis: {{condition: service_healthy}}
    healthcheck:
      test: [CMD, curl, --fail, --silent, http://localhost:8080/actuator/health]
      interval: 3s
      timeout: 3s
      retries: 60
      start_period: 60s
    cpus: 0.75
    mem_limit: 512m
    networks: [acceptance]
  edge-collector:
    image: python:3.12-alpine
    user: "1000:1000"
    read_only: true
    cap_drop: [ALL]
    security_opt: [no-new-privileges:true]
    tmpfs: ["/tmp:rw,noexec,nosuid,size=8m"]
    volumes:
      - {ROOT}/deploy/monitoring/streaming-edge-delivery-collector.py:/opt/collector.py:ro
      - {DIR}/streaming-delivery.jsonl:/var/log/nginx/streaming-delivery.jsonl:ro
    command: [python, /opt/collector.py, --log-file, /var/log/nginx/streaming-delivery.jsonl, --listen-address, 0.0.0.0:9127]
    healthcheck:
      test: [CMD, python, -c, "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9127/healthz', timeout=2).read()"]
      interval: 3s
      timeout: 10s
      retries: 10
    cpus: 0.1
    mem_limit: 64m
    networks: [acceptance]
  nginx-edge:
    image: nginx:1.28.0-alpine
    user: "1000:1000"
    read_only: true
    cap_drop: [ALL]
    security_opt: [no-new-privileges:true]
    tmpfs: ["/tmp:rw,noexec,nosuid,size=8m,uid=1000,gid=1000", "/var/cache/nginx:rw,noexec,nosuid,size=8m,uid=1000,gid=1000"]
    volumes:
      - {DIR}/edge-nginx.conf:/etc/nginx/nginx.conf:ro
      - {DIR}/streaming-delivery.jsonl:/var/log/nginx/streaming-delivery.jsonl
    ports:
      - target: 8080
        published: "0"
        host_ip: 127.0.0.1
    depends_on: [camera-gateway]
    healthcheck:
      test: [CMD-SHELL, wget --quiet --spider http://127.0.0.1:8080/healthz]
      interval: 3s
      timeout: 3s
      retries: 20
    cpus: 0.25
    mem_limit: 64m
    networks: [acceptance]
'''
    compose_yaml = compose_yaml.replace('  prometheus:\n', gateway_and_edge+'  prometheus:\n', 1)
    (DIR/'compose.yml').write_text(compose_yaml); (DIR/'compose.yml').chmod(0o600)
    state['segment_size']=len(segment)
    (DIR/'state.json').write_text(json.dumps(state)); (DIR/'state.json').chmod(0o600)
    return state


def quote_sql(s): return "'"+s.replace("'","''")+"'"


def seed_database(state):
    sql = f'''BEGIN;
INSERT INTO identity.tenants(id,slug,display_name,status) VALUES
 ('{state['tenant_a']}','phase44c2b-a','Phase 4.4C.2B synthetic tenant A','ACTIVE'),
 ('{state['tenant_b']}','phase44c2b-b','Phase 4.4C.2B synthetic tenant B','ACTIVE');
INSERT INTO identity.users(id,issuer,subject,display_name) VALUES
 ('{state['user_a']}','{ISSUER}','synthetic-user-a','Synthetic A'),
 ('{state['user_b']}','{ISSUER}','synthetic-user-b','Synthetic B');
INSERT INTO identity.tenant_memberships(tenant_id,user_id,role_code,status) VALUES
 ('{state['tenant_a']}','{state['user_a']}','OWNER','ACTIVE'),
 ('{state['tenant_b']}','{state['user_b']}','OWNER','ACTIVE');
INSERT INTO identity.tenant_quota_overrides(tenant_id,max_concurrent_viewers,reason) VALUES
 ('{state['tenant_a']}',2,'synthetic runtime acceptance'),
 ('{state['tenant_b']}',2,'synthetic runtime acceptance');
COMMIT;
INSERT INTO broadcasts(id,camera_id,public_id,tenant_id,enabled,owns_stream,playback_version,visibility,created_at,updated_at) VALUES
 ('{state['broadcast_a']}','{state['camera_a']}','{state['public_a']}','{state['tenant_a']}',TRUE,FALSE,0,'PUBLIC',now(),now()),
 ('{state['broadcast_b']}','{state['camera_b']}','{state['public_b']}','{state['tenant_b']}',TRUE,FALSE,0,'PUBLIC',now(),now());
'''
    run(['docker','compose','-p',PROJECT,'--env-file',str(DIR/'acceptance.env'),'-f',str(DIR/'compose.yml'),'exec','-T','postgres','psql','-v','ON_ERROR_STOP=1','-U','postgres','-d','phase44c2b'],input_text=sql,timeout=60)


def app_admit(url, public_id):
    credential = b64u(secrets.token_bytes(32))
    status,body=json_http(url+f'/api/playback/{public_id}/session',method='POST',body={'credential':credential},expected={200,429})
    if status != 200:
        raise RuntimeError('playback admission denied: ' + json.dumps({k: body.get(k) for k in ('code','resource','used','limit') if k in body}, sort_keys=True))
    if not body.get('token') or not body.get('sessionId'): raise RuntimeError('session admission response missing grant fields')
    return {'credential':credential,'token':body['token'],'sessionId':body['sessionId']}


def query(prom_url, expression):
    url=prom_url+'/api/v1/query?query='+urllib.parse.quote(expression,safe='')
    _,data=json_http(url)
    if data.get('status')!='success': raise RuntimeError('Prometheus query failed')
    return data['data']['result']


def wait_for(predicate, description, timeout=40):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        try:
            if predicate(): return
        except Exception:
            pass
        time.sleep(1)
    raise RuntimeError(description+' timed out')


def prom_value(prom_url, expr):
    rows=query(prom_url,expr)
    return float(rows[0]['value'][1]) if rows else 0.0


def app_hls(app_url, public_id, filename, token, expected_body=None, expected_status=200):
    global EDGE_BASE, EDGE_BODY_SAMPLES
    full=EDGE_BASE+f'/broadcast-play/{public_id}/{filename}?token='+urllib.parse.quote(token,safe='')
    req=urllib.request.Request(full,headers={'X-Streaming-Tenant-ID':'spoofed-tenant','X-Streaming-Camera-ID':'spoofed-camera'})
    report_http_request(full)
    try:
        with urllib.request.urlopen(req,timeout=12) as response:
            status=response.status; body=response.read(); headers=response.headers
    except urllib.error.HTTPError as e:
        status=e.code; body=e.read(); headers=e.headers
    if status != expected_status: raise RuntimeError('unexpected authorized media response status')
    if status == 200 and (headers.get('X-Streaming-Tenant-ID') or headers.get('X-Streaming-Camera-ID')):
        raise RuntimeError('final edge exposed internal attribution headers')
    if expected_status==200 and expected_body is not None and body!=expected_body:
        raise RuntimeError('HLS body did not match the deterministic origin payload')
    EDGE_BODY_SAMPLES.append({'public_id':public_id,'filename':filename,'bytes':len(body)})
    return body

def main():
    global CURRENT_STATE, EDGE_BASE, CAMERA_GATEWAY_BASE, EDGE_BODY_SAMPLES, KEEP_ON_FAILURE
    import argparse
    parser=argparse.ArgumentParser(description='Run isolated Phase 4.4C.2C full-chain acceptance.')
    parser.add_argument('--keep-on-failure',action='store_true',help='retain this isolated Compose project after a failed check')
    parser.add_argument('--resume-nginx-edge',nargs=2,metavar=('PROJECT','STATE_DIR'),help='reconcile and verify only nginx-edge in a retained acceptance project')
    args=parser.parse_args()
    if args.resume_nginx_edge:
        project, state_dir=args.resume_nginx_edge
        state_path=Path(state_dir)
        compose_args=['docker','compose','-p',project,'--env-file',str(state_path/'acceptance.env'),'-f',str(state_path/'compose.yml')]
        check=subprocess.run(compose_args+['config','--quiet'],cwd=ROOT)
        if check.returncode: return check.returncode
        reconcile=subprocess.run(compose_args+['up','-d','--no-deps','nginx-edge'],cwd=ROOT)
        if reconcile.returncode: return reconcile.returncode
        deadline=time.monotonic()+60
        container=project+'-nginx-edge-1'
        while time.monotonic()<deadline:
            probe=subprocess.run(['docker','inspect','--format','{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}',container],capture_output=True,text=True)
            if probe.returncode==0 and probe.stdout.strip()=='healthy':
                print(json.dumps({'status':'PASS','project':project,'service':'nginx-edge','dependencies_reconciled':False,'volumes_deleted':False}))
                return 0
            if probe.returncode==0 and probe.stdout.strip() in ('unhealthy','exited','dead'):
                subprocess.run(['docker','logs','--tail','100',container])
                return 1
            time.sleep(2)
        print(json.dumps({'status':'FAIL','project':project,'service':'nginx-edge','reason':'healthcheck timeout'}))
        return 1
    KEEP_ON_FAILURE=args.keep_on_failure
    state=None; oidc=None; failures=[]; DISCONNECT_EVIDENCE={}
    try:
        state=setup_files()
        CURRENT_STATE=state
        EDGE_BODY_SAMPLES=[]
        config=compose('config','--quiet')
        RESULTS['compose_validation']='PASS'
        compose('up','-d','postgres','redis','hls-origin','prometheus','grafana',timeout=180)
        RESULTS['postgres_init']='PASS' if health('postgres')=='healthy' else 'FAIL'
        RESULTS['redis_acl_startup']='PASS' if health('redis')=='healthy' else 'FAIL'
        RESULTS['hls_fixture']='PASS' if health('hls-origin')=='running' else 'FAIL'
        RESULTS['prometheus_startup']='PASS'
        RESULTS['grafana_startup']='PASS' if health('grafana')=='healthy' else 'FAIL'

        # The isolated HLS fixture also serves a static synthetic OAuth token and JWKS, only inside this Compose network.

        compose('up','-d','stream-a',timeout=180)
        health('stream-a',240)
        RESULTS['stream_service_first_replica']='PASS'
        seed_database(state)
        compose('up','-d','stream-b',timeout=180)
        health('stream-b',240)
        RESULTS['stream_service_second_replica']='PASS'

        compose('up','-d','camera-gateway','edge-collector','nginx-edge',timeout=180)
        health('camera-gateway',240)
        health('nginx-edge',60)
        RESULTS['camera_gateway_and_final_edge']='PASS'

        app_a='http://127.0.0.1:'+str(port('stream-a',8094))
        app_b='http://127.0.0.1:'+str(port('stream-b',8094))
        prom='http://127.0.0.1:'+str(port('prometheus',9090))
        graf='http://127.0.0.1:'+str(port('grafana',3000))
        EDGE_BASE='http://127.0.0.1:'+str(port('nginx-edge',8080))
        CAMERA_GATEWAY_BASE='http://127.0.0.1:'+str(port('camera-gateway',8080))
        set_test_stage('Camera Gateway health endpoint')
        _,gateway_health=json_http(CAMERA_GATEWAY_BASE+'/actuator/health',expected={200})
        if gateway_health.get('status')!='UP': raise RuntimeError('Camera Gateway health endpoint did not report UP')
        RESULTS['camera_gateway_health_endpoint']='PASS'
        set_test_stage('Stream Service readiness endpoints')
        for endpoint in [app_a,app_b]:
            status,_=http(endpoint+'/actuator/health/readiness',expected={200})
        wait_for(lambda: len([x for x in query(prom,'up{job="stream-service"}') if x['value'][1]=='1'])==2,'both authenticated Prometheus Stream Service targets')
        RESULTS['prometheus_oauth_scrape']='PASS'
        wait_for(lambda: len([x for x in query(prom,'up{job="edge-delivery"}') if x['value'][1]=='1'])==1,'final edge collector scrape')
        RESULTS['prometheus_edge_collector_scrape']='PASS'

        set_test_stage('Grafana health, datasource and dashboard API')
        status,health_json=json_http(graf+'/api/health',auth=('admin',state['grafana_password']),expected={200})
        RESULTS['grafana_health']='PASS'
        status,ds=json_http(graf+'/api/datasources/uid/prometheus/health',auth=('admin',state['grafana_password']),expected={200})
        if ds.get('status')!='OK': raise RuntimeError('Grafana Prometheus datasource is not healthy')
        RESULTS['grafana_datasource']='PASS'
        _,home=json_http(graf+'/api/dashboards/home',auth=('admin',state['grafana_password']),expected={200})
        if home.get('dashboard',{}).get('uid')!='streaming-platform-overview': raise RuntimeError('default home dashboard UID mismatch')
        RESULTS['grafana_home']='PASS'
        _,dash=json_http(graf+'/api/dashboards/uid/streaming-camera-telemetry',auth=('admin',state['grafana_password']),expected={200})
        if dash.get('dashboard',{}).get('uid')!='streaming-camera-telemetry': raise RuntimeError('Camera Telemetry dashboard unavailable')
        RESULTS['grafana_camera_dashboard']='PASS'

        # Existing persisted identity quota functions are exercised with synthetic tenants and a limit of two.
        set_test_stage('Authorized viewer session admission')
        s_a1=app_admit(app_a,state['public_a']); s_a2=app_admit(app_a,state['public_a']); s_b1=app_admit(app_b,state['public_b'])
        RESULTS['authorized_admission']='PASS'
        set_test_stage('Viewer quota denial')
        denied_credential=b64u(secrets.token_bytes(32))
        quota_status,_=http(app_a+f"/api/playback/{state['public_a']}/session",method='POST',body={'credential':denied_credential},expected={429})
        RESULTS['viewer_quota_enforced']='PASS'

        # Playlist-only must add request/body metrics without creating active delivery.
        set_test_stage('Playlist-only playback')
        playlist=app_hls(app_a,state['public_a'],'index.m3u8',s_a1['token'])
        if not playlist.startswith(b'#EXTM3U'): raise RuntimeError('HLS playlist response invalid')
        RESULTS['playlist_only_no_delivery']='PASS'
        RESULTS['camera_gateway_stream_service_routing']='PASS'
        wait_for(lambda: len(query(prom,'streaming_playback_authorized_sessions{camera_id="'+state['camera_a']+'"}'))>=2,'authorized session gauges')
        auth_a=prom_value(prom,'max by (tenant_id,camera_id) (streaming_playback_authorized_sessions{tenant_id="'+state['tenant_a']+'",camera_id="'+state['camera_a']+'"})')
        auth_b=prom_value(prom,'max by (tenant_id,camera_id) (streaming_playback_authorized_sessions{tenant_id="'+state['tenant_b']+'",camera_id="'+state['camera_b']+'"})')
        if auth_a!=2 or auth_b!=1: raise RuntimeError('authorized session counts differ from persisted quota state')
        active_a_pre=prom_value(prom,'max by (tenant_id,camera_id) (streaming_playback_active_delivery_sessions{tenant_id="'+state['tenant_a']+'",camera_id="'+state['camera_a']+'"})')
        if active_a_pre!=0: raise RuntimeError('playlist-only polling activated delivery')
        RESULTS['authorized_session_counts']='PASS'

        set_test_stage('Authorized HLS segment delivery')
        segment=bytes((i*31+7)%256 for i in range(state['segment_size']))
        app_hls(app_a,state['public_a'],'segment_0001.ts',s_a1['token'],segment)
        app_hls(app_a,state['public_a'],'segment_0001.ts',s_a1['token'],segment)  # retry, same logical session
        app_hls(app_b,state['public_a'],'segment_0001.ts',s_a2['token'],segment)
        app_hls(app_a,state['public_b'],'segment_0001.ts',s_b1['token'],segment)
        RESULTS['authorized_hls_segments']='PASS'

        set_test_stage('Invalid and cross-tenant grant denial')
        bad_status,_=http(EDGE_BASE+f"/broadcast-play/{state['public_a']}/segment_0001.ts?token=not-a-valid-grant",headers={'X-Streaming-Tenant-ID':state['tenant_a'],'X-Streaming-Camera-ID':state['camera_a']},expected={401,403})
        cross_status,_=http(EDGE_BASE+f"/broadcast-play/{state['public_b']}/segment_0001.ts?token="+urllib.parse.quote(s_a1['token'],safe=''),headers={'X-Streaming-Tenant-ID':state['tenant_b'],'X-Streaming-Camera-ID':state['camera_b']},expected={401,403})
        RESULTS['invalid_and_cross_tenant_grants']='PASS'

        wait_for(lambda: len(query(prom,'streaming_playback_active_delivery_sessions{tenant_id="'+state['tenant_a']+'",camera_id="'+state['camera_a']+'"}'))==2 and all(float(row['value'][1])==2 for row in query(prom,'streaming_playback_active_delivery_sessions{tenant_id="'+state['tenant_a']+'",camera_id="'+state['camera_a']+'"}')) and len(query(prom,'streaming_playback_active_delivery_sessions{tenant_id="'+state['tenant_b']+'",camera_id="'+state['camera_b']+'"}'))==2 and all(float(row['value'][1])==1 for row in query(prom,'streaming_playback_active_delivery_sessions{tenant_id="'+state['tenant_b']+'",camera_id="'+state['camera_b']+'"}')),'shared active-delivery gauges')
        raw=query(prom,'streaming_playback_active_delivery_sessions{tenant_id="'+state['tenant_a']+'",camera_id="'+state['camera_a']+'"}')
        if len(raw)!=2 or any(float(row['value'][1])!=2 for row in raw):
            raise RuntimeError('replica gauge diagnostic: '+json.dumps([{'instance':r['metric'].get('instance'),'value':r['value'][1]} for r in raw],sort_keys=True))
        if prom_value(prom,'max by (tenant_id,camera_id) (streaming_playback_active_delivery_sessions{tenant_id="'+state['tenant_a']+'",camera_id="'+state['camera_a']+'"})')!=2:
            raise RuntimeError('deduplicated shared gauge query is incorrect')
        RESULTS['replica_dedup_and_gauge_semantics']='PASS'

        # Counters are process-local and must aggregate to known response-body lengths.
        try:
            wait_for(lambda: prom_value(prom,'sum(streaming_playback_application_served_bytes_total{camera_id="'+state['camera_a']+'",media_kind="segment"})')==3*state['segment_size'] and prom_value(prom,'sum(streaming_playback_application_served_bytes_total{camera_id="'+state['camera_b']+'",media_kind="segment"})')==state['segment_size'],'known served-byte totals')
        except RuntimeError:
            rows=query(prom,'streaming_playback_application_served_bytes_total')
            raise RuntimeError('served-byte diagnostic: '+json.dumps([{'labels':{k:v for k,v in r['metric'].items() if k in ('media_kind','camera_id','tenant_id')},'value':r['value'][1]} for r in rows],sort_keys=True))
        bytes_a=prom_value(prom,'sum(streaming_playback_application_served_bytes_total{tenant_id="'+state['tenant_a']+'",camera_id="'+state['camera_a']+'",media_kind="segment"})')
        bytes_b=prom_value(prom,'sum(streaming_playback_application_served_bytes_total{tenant_id="'+state['tenant_b']+'",camera_id="'+state['camera_b']+'",media_kind="segment"})')
        if bytes_a!=3*len(segment) or bytes_b!=len(segment): raise RuntimeError('application-served byte counters do not match known segment bodies')
        plbytes=prom_value(prom,'sum(streaming_playback_application_served_bytes_total{tenant_id="'+state['tenant_a']+'",camera_id="'+state['camera_a']+'",media_kind="playlist"})')
        if plbytes!=len(playlist): raise RuntimeError('rewritten playlist byte counter mismatch')
        RESULTS['application_served_byte_accuracy']='PASS'

        # The final edge must observe the same trusted Broadcast attribution while
        # counting only successful response bodies at its own boundary.
        edge_a = 'sum(streaming_playback_delivery_bytes_total{tenant_id="'+state['tenant_a']+'",camera_id="'+state['camera_a']+'"})'
        edge_b = 'sum(streaming_playback_delivery_bytes_total{tenant_id="'+state['tenant_b']+'",camera_id="'+state['camera_b']+'"})'
        expected_a = len(playlist) + 3*len(segment)
        expected_b = len(segment)
        wait_for(lambda: prom_value(prom,edge_a)==expected_a and prom_value(prom,edge_b)==expected_b,'edge bytes matching application response bodies')
        if prom_value(prom,edge_a)!=bytes_a+plbytes or prom_value(prom,edge_b)!=bytes_b:
            raise RuntimeError('final-edge byte totals differ from known successful HTTP response bodies')
        if query(prom,'streaming_playback_delivery_bytes_total{tenant_id="spoofed-tenant"}') or query(prom,'streaming_playback_delivery_bytes_total{camera_id="spoofed-camera"}'):
            raise RuntimeError('spoofed request attribution entered edge byte metrics')
        RESULTS['final_edge_body_byte_accuracy']='PASS'

        # A direct internal Gateway request validates that trusted response
        # attribution survives the intermediate proxy; it must not count as edge.
        set_test_stage('Direct Camera Gateway trusted attribution')
        edge_before_internal=prom_value(prom,edge_a)
        direct=urllib.request.Request(CAMERA_GATEWAY_BASE+f"/broadcast-play/{state['public_a']}/segment_0001.ts?token="+urllib.parse.quote(s_a1['token'],safe=''),headers={'X-Streaming-Tenant-ID':state['tenant_b'],'X-Streaming-Camera-ID':state['camera_b']})
        report_http_request(direct.full_url)
        with urllib.request.urlopen(direct,timeout=12) as response:
            direct_body=response.read()
            trusted_tenant=response.headers.get('X-Streaming-Tenant-ID')
            trusted_camera=response.headers.get('X-Streaming-Camera-ID')
        if len(direct_body)!=len(segment) or trusted_tenant!=state['tenant_a'] or trusted_camera!=state['camera_a']:
            raise RuntimeError('Camera Gateway did not preserve trusted Stream Service attribution')
        time.sleep(3)
        if prom_value(prom,edge_a)!=edge_before_internal:
            raise RuntimeError('internal Camera Gateway request duplicated final-edge accounting')
        RESULTS['trusted_attribution_gateway_hop']='PASS'
        RESULTS['internal_proxy_not_double_counted']='PASS'

        # Invalid/cross-tenant failures must be globally counted without tenant/camera attribution.
        denied_series=query(prom,'streaming_playback_delivery_errors_total{reason="denied"}')
        if not denied_series or any(row['metric'].get('tenant_id')!='unattributed' or row['metric'].get('camera_id')!='unattributed' for row in denied_series): raise RuntimeError('untrusted grant errors leaked entity attribution')
        RESULTS['untrusted_error_cardinality']='PASS'

        # Execute all five newly provisioned telemetry panel expressions through Grafana's datasource proxy.
        set_test_stage('Grafana playback dashboard queries')
        _,dashboard=json_http(graf+'/api/dashboards/uid/streaming-camera-telemetry',auth=('admin',state['grafana_password']))
        panel_exprs=[]
        for panel in dashboard['dashboard'].get('panels',[]):
            for target in panel.get('targets',[]):
                expr=target.get('expr','')
                if 'streaming_playback_' in expr:
                    expr=expr.replace(chr(36)+'{camera_id}',state['camera_a']).replace(chr(36)+'{tenant_id}',state['tenant_a']).replace('$__rate_interval','30s').replace('$__range','5m')
                    panel_exprs.append(expr)
        if len(panel_exprs)<5: raise RuntimeError('Camera Telemetry dashboard is missing playback panels')
        for expr in panel_exprs:
            qurl=graf+'/api/datasources/proxy/uid/prometheus/api/v1/query?query='+urllib.parse.quote(expr,safe='')
            _,qdata=json_http(qurl,auth=('admin',state['grafana_password']),expected={200})
            if qdata.get('status')!='success': raise RuntimeError('Grafana dashboard query failed')
        RESULTS['grafana_dashboard_queries']='PASS'

        # Slow a large synthetic response and close the client after a small read.
        # Nginx $body_bytes_sent is the policy source for disconnect accounting.
        set_test_stage('Client disconnect partial response')
        large_url=EDGE_BASE+f"/broadcast-play/{state['public_a']}/large_segment.ts?token="+urllib.parse.quote(s_a1['token'],safe='')
        app_large_before=prom_value(prom,'sum(streaming_playback_application_served_bytes_total{tenant_id="'+state['tenant_a']+'",camera_id="'+state['camera_a']+'",media_kind="segment"})')
        status,client_read=read_prefix_then_reset(large_url,1024)
        if status!=200 or client_read!=1024:
            raise RuntimeError('disconnect fixture did not return HTTP 200 and the requested body prefix')
        deadline=time.monotonic()+15
        disconnect_event=None
        while time.monotonic()<deadline:
            for line in (DIR/'streaming-delivery.jsonl').read_text().splitlines():
                try: event=json.loads(line)
                except Exception: continue
                if event.get('uri')==f"/broadcast-play/{state['public_a']}/large_segment.ts" and event.get('status')==200 and event.get('tenant_id')==state['tenant_a'] and event.get('camera_id')==state['camera_a'] and event.get('media_kind')=='segment' and 0<int(event.get('body_bytes_sent',0))<state['large_segment_size']:
                    disconnect_event=event
            if disconnect_event: break
            time.sleep(0.2)
        if not disconnect_event: raise RuntimeError('Nginx did not record the throttled disconnect response')
        ng_bytes=int(disconnect_event['body_bytes_sent'])
        if not 0<ng_bytes<state['large_segment_size']:
            raise RuntimeError('Nginx disconnect byte count is not a partial body')
        wait_for(lambda: prom_value(prom,edge_a)==expected_a+ng_bytes,'collector ingestion of disconnect body count')
        app_large_after=prom_value(prom,'sum(streaming_playback_application_served_bytes_total{tenant_id="'+state['tenant_a']+'",camera_id="'+state['camera_a']+'",media_kind="segment"})')
        if app_large_after-app_large_before!=state['large_segment_size']:
            raise RuntimeError('application byte counter did not record prepared large response body')
        RESULTS['client_disconnect_accounting']='PASS'
        DISCONNECT_EVIDENCE={'client_read_prefix_bytes':client_read,'nginx_body_bytes_sent':ng_bytes,
                             'application_prepared_body_bytes':int(app_large_after-app_large_before),
                             'request_completion':disconnect_event.get('request_completion','')}

        # Stop only the project-scoped collector and prove delivery stays live.
        set_test_stage('Playback while edge collector is stopped')
        compose('stop','edge-collector')
        body_after_collector_stop=app_hls(app_a,state['public_a'],'segment_0001.ts',s_a1['token'],segment)
        if len(body_after_collector_stop)!=len(segment): raise RuntimeError('playback failed while edge collector was stopped')
        RESULTS['collector_failure_playback_independence']='PASS'
        set_test_stage('Edge collector recovery and scrape')
        compose('start','edge-collector')
        health('edge-collector',30)
        wait_for(lambda: any(t.get('labels',{}).get('job')=='edge-delivery' and t.get('health')=='up' for t in json_http(prom+'/api/v1/targets?state=active')[1]['data']['activeTargets']),'edge collector recovery scrape')
        RESULTS['collector_recovery']='PASS'

        # Expire one segment session by inactivity while its persisted viewer grant remains authorized.
        set_test_stage('Delivery inactivity TTL and authorization retention')
        wait_for(lambda: prom_value(prom,'max by (tenant_id,camera_id) (streaming_playback_active_delivery_sessions{tenant_id="'+state['tenant_b']+'",camera_id="'+state['camera_b']+'"})')==0,'active delivery inactivity TTL',timeout=20)
        if prom_value(prom,'max by (tenant_id,camera_id) (streaming_playback_authorized_sessions{tenant_id="'+state['tenant_b']+'",camera_id="'+state['camera_b']+'"})')!=1:
            raise RuntimeError('delivery inactivity TTL incorrectly terminated authorized session')
        RESULTS['delivery_ttl']='PASS'

        # Revoke a still-active logical viewer via the existing release API and confirm the shared member disappears.
        set_test_stage('Viewer session revocation and shared gauge cleanup')
        app_hls(app_a,state['public_a'],'segment_0001.ts',s_a1['token'],segment)
        app_hls(app_b,state['public_a'],'segment_0001.ts',s_a2['token'],segment)
        wait_for(lambda: prom_value(prom,'max by (tenant_id,camera_id) (streaming_playback_active_delivery_sessions{tenant_id="'+state['tenant_a']+'",camera_id="'+state['camera_a']+'"})')==2,'reactivated sessions before revoke')
        status,_=http(app_b+f"/api/playback/{state['public_a']}/session",method='DELETE',body={'credential':s_a1['credential']},expected={204})
        wait_for(lambda: prom_value(prom,'max by (tenant_id,camera_id) (streaming_playback_active_delivery_sessions{tenant_id="'+state['tenant_a']+'",camera_id="'+state['camera_a']+'"})')==1,'revocation cleanup')
        if prom_value(prom,'max by (tenant_id,camera_id) (streaming_playback_authorized_sessions{tenant_id="'+state['tenant_a']+'",camera_id="'+state['camera_a']+'"})')!=1:
            raise RuntimeError('revocation did not update persisted authorized count')
        RESULTS['revoked_session_cleanup']='PASS'

        # Remove only the test user's telemetry-key ACL pattern. A successful HLS response must remain independent.
        set_test_stage('Playback while telemetry Redis key access is denied')
        admin=state['redis_admin_password']
        run(['docker','exec','-e','REDISCLI_AUTH='+admin,f'{PROJECT}-redis-1','redis-cli','--user','acceptance_admin','ACL','SETUSER','default','resetkeys','~streaming:playback:rate:v1:*'])
        status,_=http(app_a+f"/broadcast-play/{state['public_a']}/segment_0001.ts?token="+urllib.parse.quote(s_a2['token'],safe=''),expected={200})
        if status!=200: raise RuntimeError('playback failed while telemetry Redis key ACL denied')
        wait_for(lambda: prom_value(prom,'streaming_playback_telemetry_failures_total')>0,'telemetry failure counter')
        RESULTS['telemetry_redis_failure_fail_open']='PASS'
        run(['docker','exec','-e','REDISCLI_AUTH='+admin,f'{PROJECT}-redis-1','redis-cli','--user','acceptance_admin','ACL','SETUSER','default','resetkeys','~streaming:playback:rate:v1:*','~streaming:playback:telemetry:v1:*'])

        # Expire remaining synthetic viewer sessions and allow the application cleanup jobs to prune idle meters.
        set_test_stage('Expired authorization and idle metric entity cleanup')
        expire_sql="UPDATE viewer_sessions SET expires_at=now()-interval '1 second' WHERE tenant_id IN ('"+state['tenant_a']+"','"+state['tenant_b']+"');"
        run(['docker','compose','-p',PROJECT,'--env-file',str(DIR/'acceptance.env'),'-f',str(DIR/'compose.yml'),'exec','-T','postgres','psql','-v','ON_ERROR_STOP=1','-U','postgres','-d','phase44c2b','-c',expire_sql])
        wait_for(lambda: prom_value(prom,'sum(streaming_playback_authorized_sessions{tenant_id=~"'+state['tenant_a']+'|'+state['tenant_b']+'"})')==0,'expired authorized session cleanup',timeout=30)
        wait_for(lambda: len(query(prom,'streaming_playback_authorized_sessions{tenant_id=~"'+state['tenant_a']+'|'+state['tenant_b']+'"}'))==0,'inactive entity meter cleanup',timeout=35)
        RESULTS['authorized_expiry_and_entity_cleanup']='PASS'

        set_test_stage('Runtime metric cardinality budget')
        budget=query(prom,'count({__name__=~"streaming_playback_.*",tenant_id!=""})')
        budget_count=sum(float(item['value'][1]) for item in budget)
        if budget_count>2*41*2: raise RuntimeError('observed entity metric series exceed the calculated two-pair/two-replica budget')
        RESULTS['runtime_cardinality_budget']='PASS'

        targets=json_http(prom+'/api/v1/targets?state=active')[1]['data']['activeTargets']
        stream_targets=[t for t in targets if t.get('labels',{}).get('job')=='stream-service']
        if len(stream_targets)!=2 or any(t.get('health')!='up' for t in stream_targets): raise RuntimeError('Prometheus Stream Service targets not UP')
        RESULTS['prometheus_targets']='PASS'
        RESULTS['status']='PASS'
        evidence={'project':PROJECT,'runtime_host':'VMware-Ryzen','timestamp_utc':datetime.now(timezone.utc).isoformat(),
                  'stream_service_image_id':run(['docker','image','inspect','--format','{{.Id}}',IMAGE]).stdout.strip(),
                  'stream_service_replicas':2,'prometheus_scrape_targets_up':2,'active_sessions_observed':{'tenant_a_camera_a_peak':2,'tenant_b_camera_b_peak':1},
                  'segment_payload_bytes':state['segment_size'],'segment_application_bytes':{'tenant_a_camera_a':3*state['segment_size'],'tenant_b_camera_b':state['segment_size']},
                  'playlist_application_bytes':len(playlist),'edge_success_body_bytes':{'tenant_a_camera_a':int(expected_a),'tenant_b_camera_b':int(expected_b)},
                  'internal_gateway_request_bytes_not_counted':len(direct_body),'disconnect':DISCONNECT_EVIDENCE,
                  'gauge_replica_samples':len(raw),'entity_series_observed_at_peak':int(budget_count),
                  'test_results':RESULTS,'topology_status':{'single_host_streaming':'PASS','customer_ingress':'NOT RUN','external_gateway':'NOT RUN'}}
        (DIR/'runtime-evidence.json').write_text(json.dumps(evidence,indent=2)+'\n'); (DIR/'runtime-evidence.json').chmod(0o600)
        print(json.dumps({'status':'PASS','project':PROJECT,'checks':RESULTS,'segment_bytes':state['segment_size'],'replicas':2,'prometheus_targets_up':2,'sanitized_evidence':str(DIR/'runtime-evidence.json')},sort_keys=True))
    except Exception as error:
        RESULTS['status']='FAIL'
        diagnostic_path=None
        diagnostic_error=None
        if DIR.exists():
            try: diagnostic_path=capture_failure_diagnostics()
            except Exception as capture_error:
                diagnostic_error=type(capture_error).__name__+': '+str(capture_error)
        print(json.dumps({'status':'FAIL','reason':str(error),'stage':CURRENT_TEST_STAGE,
                          'last_http_request':CURRENT_HTTP_REQUEST,'checks':RESULTS,'project':PROJECT,
                          'sanitized_diagnostics':diagnostic_path,
                          'diagnostic_capture_error':diagnostic_error,
                          'project_retained':bool(KEEP_ON_FAILURE)},sort_keys=True))
        failures.append(error)
    finally:
        if oidc:
            oidc.terminate()
            try: oidc.wait(timeout=3)
            except subprocess.TimeoutExpired: oidc.kill()
        if DIR.exists() and not (failures and KEEP_ON_FAILURE):
            p=compose('down','--remove-orphans',check=False,timeout=120)
            if p.returncode and not failures:
                failures.append(RuntimeError('isolated Compose cleanup failed'))
                print(json.dumps({'cleanup':'FAIL','project':PROJECT}))
            elif p.returncode==0:
                print(json.dumps({'cleanup':'PASS','project':PROJECT,'volumes_deleted':False}))
        elif DIR.exists() and failures and KEEP_ON_FAILURE:
            print(json.dumps({'cleanup':'SKIPPED','project':PROJECT,'reason':'--keep-on-failure','volumes_deleted':False}))
    return 1 if failures else 0

if __name__=='__main__':
    sys.exit(main())
