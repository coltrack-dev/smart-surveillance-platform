#!/usr/bin/env python3
"""Loopback-only Nginx reference-edge route/header/log smoke test.

Uses the already-built player image as the Nginx runtime and synthetic HTTP
upstreams. It does not start application services or contact external hosts.
"""

from __future__ import annotations

import http.client
import json
import os
import pathlib
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[1]
EDGE_CONF = ROOT / "deploy/nginx/streaming-edge.conf.example"
HEADERS_CONF = ROOT / "deploy/nginx/streaming-forwarded-headers.conf"
IMAGE = os.environ.get("PHASE37B_EDGE_NGINX_IMAGE",
                       "sha256:2fc2a1cc4cfdac8c053829b9b8fe2d1bb58fae058810ebc48d859dde68a81b09")
EDGE_NAME = "phase37b-edge-loopback-smoke"
HOSTS = ("api.example.invalid", "watch.example.invalid", "id.example.invalid")
PUBLIC_ID = "12345678-1234-4234-8234-123456789abc"


class Recorder(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        self.respond()

    def do_POST(self):
        self.respond()

    def do_DELETE(self):
        self.respond()

    def do_OPTIONS(self):
        self.respond()

    def respond(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length:
            self.rfile.read(length)
        body = json.dumps({
            "method": self.command,
            "path": self.path,
            "host": self.headers.get("Host"),
            "xff": self.headers.get("X-Forwarded-For"),
            "real_ip": self.headers.get("X-Real-IP"),
            "xfh": self.headers.get("X-Forwarded-Host"),
            "proto": self.headers.get("X-Forwarded-Proto"),
            "port": self.headers.get("X-Forwarded-Port"),
            "forwarded": self.headers.get("Forwarded"),
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "https://watch.example.invalid")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def request(port: int, host: str, method: str, path: str,
            extra_headers: dict[str, str] | None = None) -> tuple[int, bytes, dict[str, str]]:
    import ssl
    context = ssl._create_unverified_context()
    connection = http.client.HTTPSConnection("127.0.0.1", port,
                                               context=context, timeout=5)
    headers = {"Host": host, **(extra_headers or {})}
    connection.request(method, path, headers=headers)
    response = connection.getresponse()
    result = response.status, response.read(), {key.lower(): value for key, value in response.getheaders()}
    connection.close()
    return result


def main() -> None:
    if shutil.which("docker") is None or shutil.which("openssl") is None:
        raise SystemExit("docker and openssl are required")
    if not subprocess.run(["docker", "image", "inspect", IMAGE],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
        raise SystemExit(f"verified local edge image unavailable: {IMAGE}")

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
    upstream_port = upstream.server_address[1]
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    edge_port = int(os.environ.get("PHASE37B_EDGE_PORT", free_port()))
    try:
        with tempfile.TemporaryDirectory(prefix="phase37b-edge-") as temp:
            work = pathlib.Path(temp)
            subprocess.run([
                "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                "-keyout", str(work / "privatekey.pem"),
                "-out", str(work / "fullchain.pem"), "-days", "1",
                "-subj", "/CN=example.invalid",
                "-addext", "subjectAltName=DNS:api.example.invalid,DNS:watch.example.invalid,DNS:id.example.invalid",
            ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

            config = EDGE_CONF.read_text(encoding="utf-8")
            config = config.replace("listen 443 ssl", f"listen 127.0.0.1:{edge_port} ssl")
            config = config.replace("proxy_set_header X-Forwarded-Port 443;",
                                    f"proxy_set_header X-Forwarded-Port {edge_port};")
            config = config.replace("127.0.0.1:5173", "127.0.0.1:" + os.environ.get("PHASE37B_PLAYER_UPSTREAM", str(upstream_port)))
            config = config.replace("127.0.0.1:8081", "127.0.0.1:" + os.environ.get("PHASE37B_API_UPSTREAM", str(upstream_port)))
            config = config.replace("127.0.0.1:8180", "127.0.0.1:" + os.environ.get("PHASE37B_KEYCLOAK_UPSTREAM", str(upstream_port)))
            config = config.replace("/etc/nginx/snippets/streaming-forwarded-headers.conf",
                                    "/etc/nginx/snippets/streaming-forwarded-headers.conf")
            (work / "nginx.conf").write_text(config, encoding="utf-8")
            forwarded = HEADERS_CONF.read_text(encoding="utf-8").replace(
                "proxy_set_header X-Forwarded-Port 443;",
                f"proxy_set_header X-Forwarded-Port {edge_port};")
            (work / "streaming-forwarded-headers.conf").write_text(forwarded, encoding="utf-8")
            (work / "access.log").touch()
            (work / "error.log").touch()
            (work / "mime.types").write_text(
                "types { text/html html; text/css css; application/javascript js; }\n",
                encoding="utf-8")
            config = (work / "nginx.conf").read_text(encoding="utf-8")
            config = config.replace("/etc/nginx/mime.types", "/etc/nginx/mime.types")
            (work / "nginx.conf").write_text(config, encoding="utf-8")

            mounts = [
                f"{work / 'nginx.conf'}:/etc/nginx/nginx.conf:ro",
                f"{work / 'mime.types'}:/etc/nginx/mime.types:ro",
                f"{work / 'streaming-forwarded-headers.conf'}:/etc/nginx/snippets/streaming-forwarded-headers.conf:ro",
                f"{work / 'fullchain.pem'}:/etc/nginx/tls/streaming/fullchain.pem:ro",
                f"{work / 'privatekey.pem'}:/etc/nginx/tls/streaming/privatekey.pem:ro",
                f"{work / 'access.log'}:/var/log/nginx/streaming-access.log",
                f"{work / 'error.log'}:/var/log/nginx/error.log",
            ]
            subprocess.run(["docker", "rm", "-f", EDGE_NAME],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["docker", "run", "-d", "--rm", "--name", EDGE_NAME,
                            "--network", "host", *[item for mount in mounts
                            for item in ("-v", mount)], IMAGE], check=True,
                           stdout=subprocess.DEVNULL)
            try:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    try:
                        status, _, _ = request(edge_port, "watch.example.invalid", "GET", "/")
                        if status == 200:
                            break
                    except OSError:
                        time.sleep(0.2)
                else:
                    logs = subprocess.run(["docker", "logs", EDGE_NAME],
                                          capture_output=True, text=True).stderr[-2000:]
                    raise AssertionError(f"Nginx did not become ready: {logs}")

                status, body, _ = request(
                    edge_port, "api.example.invalid", "POST",
                    f"/api/playback/{PUBLIC_ID}/session?grant=synthetic-secret",
                    {"Host": "api.example.invalid:9999",
                     "X-Forwarded-For": "203.0.113.99", "X-Real-IP": "203.0.113.99",
                     "X-Forwarded-Host": "evil.example", "X-Forwarded-Proto": "http",
                     "X-Forwarded-Port": "1234", "Forwarded": "for=203.0.113.99"})
                observed = json.loads(body)
                assert status == 200 and observed["xff"] == "127.0.0.1", observed
                assert observed["real_ip"] == "127.0.0.1" and observed["proto"] == "https", observed
                assert observed["xfh"] == "api.example.invalid" and observed["port"] == str(edge_port), observed
                assert observed["forwarded"] is None, observed

                for method, path in (
                    ("DELETE", f"/api/playback/{PUBLIC_ID}/session"),
                    ("OPTIONS", f"/api/playback/{PUBLIC_ID}/session"),
                    ("GET", f"/broadcast-play/{PUBLIC_ID}/index.m3u8"),
                    ("OPTIONS", f"/broadcast-play/{PUBLIC_ID}/index.m3u8"),
                ):
                    status, _, _ = request(edge_port, "api.example.invalid", method, path)
                    assert status == 200, f"allowlisted route {method} {path}: {status}"

                for path in ("/internal/media-auth", "/media-hls/a/index.m3u8",
                             "/metrics", "/actuator/health", "/api/v1/cameras",
                             f"/api/playback/{PUBLIC_ID}/token"):
                    status, _, _ = request(edge_port, "api.example.invalid", "GET", path)
                    assert status == 404, f"{path}: expected 404, got {status}"
                status, _, _ = request(edge_port, "api.example.invalid", "POST",
                                    f"/broadcast-play/{PUBLIC_ID}/index.m3u8")
                assert status == 405, f"wrong Broadcast method: {status}"

                discovery_path = "/realms/streaming/.well-known/openid-configuration"
                for _ in range(4):
                    status, body, headers = request(edge_port, "id.example.invalid", "GET", discovery_path)
                    if status not in (301, 302, 307, 308):
                        break
                    location = urllib.parse.urljoin(
                        f"https://id.example.invalid:{edge_port}{discovery_path}",
                        headers.get("location", ""))
                    parsed = urllib.parse.urlparse(location)
                    assert (parsed.scheme, parsed.hostname, parsed.port) == (
                        "https", "id.example.invalid", edge_port), "Keycloak redirect escaped the configured TLS origin"
                    discovery_path = parsed.path + ("?" + parsed.query if parsed.query else "")
                assert status == 200, f"Keycloak discovery returned HTTP {status}; location={headers.get('location', '').split('?')[0]}"
                discovery = json.loads(body)
                if os.environ.get("PHASE37B_KEYCLOAK_UPSTREAM"):
                    expected_issuer = f"https://id.example.invalid:{edge_port}/realms/streaming"
                    assert status == 200 and discovery["issuer"] == expected_issuer, discovery
                else:
                    assert status == 200 and discovery["host"] == "id.example.invalid", discovery
                for path in ("/admin/", "/health", "/metrics", "/realms/master/"):
                    status, _, _ = request(edge_port, "id.example.invalid", "GET", path)
                    assert status == 404, f"Keycloak private path {path}: {status}"

                status, _, _ = request(edge_port, "unknown.example.invalid", "GET", "/")
                assert status == 421, f"unknown host: {status}"

                access = (work / "access.log").read_text(encoding="utf-8")
                assert "synthetic-secret" not in access and "?" not in access, access
                assert "POST /api/playback/" in access
                if os.environ.get("PHASE37B_BROWSER_OIDC") == "1":
                    browser_env = os.environ.copy()
                    browser_env["PHASE37B_EDGE_PORT"] = str(edge_port)
                    subprocess.run([
                        "node", str(ROOT / "frontend/tests/phase37b-production-edge-oidc.mjs")
                    ], cwd=ROOT / "frontend", env=browser_env, check=True, timeout=90)
                print(json.dumps({
                    "result": "PASS",
                    "checks": ["synthetic TLS and host routing", "loopback listener",
                               "forwarded-header overwrite", "Broadcast route/method allowlist",
                               "private API and Keycloak path denial", "unknown host denial",
                               "query-token access-log redaction"],
                    "edge_bind": f"127.0.0.1:{edge_port}",
                    "upstream": "synthetic HTTP recorder on 127.0.0.1",
                    "secrets_in_access_log": False,
                }, sort_keys=True))
            finally:
                subprocess.run(["docker", "stop", EDGE_NAME],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finally:
        upstream.shutdown()
        upstream.server_close()


if __name__ == "__main__":
    main()
