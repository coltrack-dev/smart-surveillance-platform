#!/usr/bin/env python3
"""Allow only the Docker API reads required by the container metrics collector."""

import os
import re
import threading
import time
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import URLError
from urllib.parse import parse_qsl, urlsplit
from urllib.request import Request, urlopen


UPSTREAM = os.environ.get("DOCKER_API_UPSTREAM", "http://docker-api-proxy:2375")
CONTAINER_ID = re.compile(r"[0-9a-f]{64}\Z")
SERVICE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
ALLOWED_PROJECTS = frozenset(filter(None, os.environ.get(
    "DOCKER_ALLOWED_PROJECTS", "phase426b-imac18-2,streaming-monitoring").split(",")))
ALLOWED_CONTAINER_IDS = set()
ALLOWED_IDS_UPDATED = 0.0
ALLOWED_IDS_LOCK = threading.Lock()
ALLOWED_IDS_MAX_AGE_SECONDS = 60


def sanitize_container_list(payload, allowed_projects=ALLOWED_PROJECTS):
    if not isinstance(payload, list):
        raise ValueError("Docker API returned an invalid container list")
    sanitized = []
    allowed_ids = set()
    for item in payload:
        if not isinstance(item, dict):
            continue
        container_id = item.get("Id", "")
        labels = item.get("Labels") or {}
        if not isinstance(labels, dict):
            continue
        project = labels.get("com.docker.compose.project")
        service = labels.get("com.docker.compose.service")
        if (not isinstance(container_id, str) or not CONTAINER_ID.fullmatch(container_id)
                or not isinstance(project, str) or project not in allowed_projects or not isinstance(service, str)
                or not SERVICE_NAME.fullmatch(service)):
            continue
        safe_name = f"/{project}-{service}-{container_id[:12]}"
        sanitized.append({"Id": container_id, "Names": [safe_name],
                          "Labels": {"com.docker.compose.project": project,
                                     "com.docker.compose.service": service}})
        allowed_ids.add(container_id)
    return sanitized, allowed_ids


def allowed_request(method, target, headers, allowed_ids=()):
    if method != "GET" or headers.get("Transfer-Encoding"):
        return False
    try:
        if int(headers.get("Content-Length", "0")) != 0:
            return False
    except ValueError:
        return False
    parsed = urlsplit(target)
    if parsed.scheme or parsed.netloc or parsed.fragment:
        return False
    if parsed.path != target.split("?", 1)[0]:
        return False
    try:
        query = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        return False
    if parsed.path == "/v1.44/containers/json":
        return query == [("all", "0")]
    match = re.fullmatch(r"/v1\.44/containers/([0-9a-f]{64})/stats", parsed.path)
    return bool(match and CONTAINER_ID.fullmatch(match.group(1))
                and match.group(1) in allowed_ids and query == [("stream", "false")])


def current_allowed_ids():
    with ALLOWED_IDS_LOCK:
        if time.monotonic() - ALLOWED_IDS_UPDATED > ALLOWED_IDS_MAX_AGE_SECONDS:
            return set()
        return set(ALLOWED_CONTAINER_IDS)


def update_allowed_ids(container_ids):
    global ALLOWED_IDS_UPDATED
    with ALLOWED_IDS_LOCK:
        ALLOWED_CONTAINER_IDS.clear()
        ALLOWED_CONTAINER_IDS.update(container_ids)
        ALLOWED_IDS_UPDATED = time.monotonic()


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def do_GET(self):
        if self.path == "/-/healthy":
            body = b"ok\n"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self._proxy()

    def do_POST(self):
        self.send_error(403)

    def do_PUT(self):
        self.send_error(403)

    def do_PATCH(self):
        self.send_error(403)

    def do_DELETE(self):
        self.send_error(403)

    def do_HEAD(self):
        self.send_error(403)

    def do_OPTIONS(self):
        self.send_error(403)

    def _proxy(self):
        if not allowed_request(self.command, self.path, self.headers, current_allowed_ids()):
            self.send_error(403)
            return
        request = Request(UPSTREAM + self.path, method="GET", headers={"Accept": "application/json"})
        try:
            with urlopen(request, timeout=10) as response:
                body = response.read(MAX_RESPONSE_BYTES + 1)
                status = response.status
                content_type = response.headers.get("Content-Type", "application/json")
        except (OSError, URLError, TimeoutError):
            self.send_error(502)
            return
        if len(body) > MAX_RESPONSE_BYTES:
            self.send_error(502)
            return
        if self.path == "/v1.44/containers/json?all=0":
            try:
                safe_payload, allowed_ids = sanitize_container_list(json.loads(body))
                body = json.dumps(safe_payload, separators=(",", ":")).encode()
                update_allowed_ids(allowed_ids)
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                self.send_error(502)
                return
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def log_message(self, *_args):
        return


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 2376), Handler).serve_forever(poll_interval=1)
