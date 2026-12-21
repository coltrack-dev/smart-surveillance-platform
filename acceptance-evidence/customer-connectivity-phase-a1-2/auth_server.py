#!/usr/bin/env python3
"""Synthetic fail-closed MediaMTX callback; never logs credentials or requests."""
import hmac
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATE_FILE = os.environ.get("CC_A12_STATE_FILE", "/run/cc-a12/state.json")
COUNTERS = {"requests": 0, "authorized": 0, "denied": 0, "errors": 0,
            "denied_principal": 0, "denied_secret": 0, "denied_state": 0,
            "denied_action": 0, "denied_path": 0, "denied_tenant": 0,
            "denied_assignment": 0, "denied_expiry": 0, "denied_role": 0}


class Handler(BaseHTTPRequestHandler):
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
            body = ("\n".join(f"cc_a12_auth_{k} {v}" for k, v in COUNTERS.items()) + "\n").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.reply(404)

    def do_POST(self):
        if self.path != "/authorize":
            self.reply(404)
            return
        COUNTERS["requests"] += 1
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size < 2 or size > 8192:
                raise ValueError("bounded request rejected")
            request = json.loads(self.rfile.read(size))
            with open(STATE_FILE, "rb") as stream:
                state = json.load(stream)
            if state.get("unavailable"):
                COUNTERS["errors"] += 1
                self.reply(503)
                return
            principal = state.get("principals", {}).get(request.get("user", ""))
            agent = state.get("agents", {}).get(principal.get("agent_id")) if principal else None
            checks = [
                ("denied_principal", principal is not None and agent is not None),
                ("denied_secret", bool(principal and hmac.compare_digest(principal.get("secret", ""), request.get("password", "") or ""))),
                ("denied_state", bool(principal and principal.get("state") == "ACTIVE")),
                ("denied_action", bool(principal and request.get("action") in principal.get("actions", []))),
                ("denied_path", bool(principal and request.get("path") == principal.get("path"))),
                ("denied_tenant", bool(principal and agent and principal.get("tenant_id") == agent.get("tenant_id"))),
                ("denied_assignment", bool(principal and agent and principal.get("camera_id") in agent.get("assigned_cameras", []))),
                ("denied_expiry", bool(principal and (principal.get("expires_at") is None or float(principal["expires_at"]) > time.time()))),
                ("denied_role", request.get("action") in ("publish", "read")),
            ]
            for reason, passed in checks:
                if not passed:
                    COUNTERS[reason] += 1
            allowed = all(passed for _, passed in checks)
            if not allowed:
                COUNTERS["denied"] += 1
                self.reply(401)
                return
            COUNTERS["authorized"] += 1
            expiry = principal.get("expires_at")
            body = json.dumps({"expireAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(expiry))}).encode() if expiry else b""
            self.reply(200, body)
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            COUNTERS["errors"] += 1
            self.reply(503)


ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
