#!/usr/bin/env python3
"""Isolated synthetic MediaMTX HTTP auth callback; no credential values are logged."""
import hmac
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATE_FILE = os.environ.get("CC_A11_STATE_FILE", "/run/cc-a11/state.json")
COUNTERS = {"requests": 0, "authorized": 0, "denied": 0, "errors": 0,
            "denied_principal": 0, "denied_secret": 0, "denied_state": 0,
            "denied_action": 0, "denied_protocol": 0, "denied_path": 0,
            "denied_agent": 0, "denied_tenant": 0, "denied_assignment": 0,
            "denied_expiry": 0}


class Handler(BaseHTTPRequestHandler):
    server_version = "cc-a11-auth/1"

    def log_message(self, _format, *_args):
        return

    def reply(self, code, body=b""):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self.reply(204)
        elif self.path == "/metrics":
            lines = [f"cc_a11_auth_{key} {value}" for key, value in COUNTERS.items()]
            payload = ("\n".join(lines) + "\n").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        else:
            self.reply(404)

    def do_POST(self):
        if self.path != "/authorize":
            self.reply(404)
            return
        COUNTERS["requests"] += 1
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 2 or length > 8192:
                raise ValueError("bounded request rejected")
            request = json.loads(self.rfile.read(length))
            with open(STATE_FILE, "rb") as state_stream:
                state = json.load(state_stream)
            if state.get("unavailable"):
                COUNTERS["errors"] += 1
                self.reply(503)
                return
            principal = state["principals"].get(request.get("user", ""))
            reason = None
            if not principal:
                reason = "denied_principal"
            elif not hmac.compare_digest(principal.get("secret", ""), request.get("password", "") or ""):
                reason = "denied_secret"
            elif principal.get("state") != "ACTIVE":
                reason = "denied_state"
            elif request.get("action") not in principal.get("actions", []):
                reason = "denied_action"
            action = request.get("action")
            protocol = request.get("protocol")
            if reason is None and not ((action == "publish" and protocol in ("rtsp", "srt"))
                                      or (action == "read" and protocol in ("rtsp", "hls"))):
                reason = "denied_protocol"
            if reason is None and request.get("path") != principal.get("path"):
                reason = "denied_path"
            agent_id = principal.get("agent_id") if principal else None
            if reason is None and agent_id not in state.get("agents", {}):
                reason = "denied_agent"
            agent = state.get("agents", {}).get(agent_id, {})
            if reason is None and agent.get("tenant_id") != principal.get("tenant_id"):
                reason = "denied_tenant"
            if reason is None and principal.get("camera_id") not in agent.get("assigned_cameras", []):
                reason = "denied_assignment"
            expiry = principal.get("expires_at") if principal else None
            if expiry is not None and float(expiry) <= time.time():
                reason = "denied_expiry"
            if reason is not None:
                COUNTERS["denied"] += 1
                COUNTERS[reason] += 1
                self.reply(401)
                return
            COUNTERS["authorized"] += 1
            body = b""
            if expiry is not None:
                body = json.dumps({"expireAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(expiry))}).encode()
            self.reply(200, body)
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            COUNTERS["errors"] += 1
            self.reply(503)


ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
