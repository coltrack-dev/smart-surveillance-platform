#!/usr/bin/env python3
"""Isolated persistent lease/session reconciler prototype for MediaMTX 1.13.1."""
import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request

CONTAINER = "cc-a12-runtime-publisher-lab"


class Reconciler:
    def __init__(self, db_path, *, fail_api=False):
        self.db_path = db_path
        self.fail_api = fail_api
        with self.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS camera_lease (
                path TEXT PRIMARY KEY, epoch INTEGER NOT NULL, generation INTEGER NOT NULL,
                session_id TEXT NOT NULL, lease_until REAL NOT NULL, state TEXT NOT NULL,
                last_error TEXT NOT NULL DEFAULT '')""")

    def db(self):
        db = sqlite3.connect(self.db_path, timeout=3)
        db.row_factory = sqlite3.Row
        os.chmod(self.db_path, 0o600)
        return db

    def api(self, method, path):
        if self.fail_api:
            raise OSError("injected MediaMTX API outage")
        result = subprocess.run([
            "docker", "exec", CONTAINER, "curl", "--connect-timeout", "1", "--max-time", "2",
            "-sS", "-w", "\\n%{http_code}",
            "-X", method, "http://mediamtx:9997" + path,
        ], capture_output=True, text=True, timeout=4)
        if result.returncode != 0:
            detail = result.stderr.strip()[:120] or "API request failed"
            raise OSError(detail)
        body, _, status = result.stdout.rpartition("\n")
        if status not in ("200", "204"):
            raise OSError("MediaMTX API " + status + ": " + body[:100])
        return json.loads(body or "{}") if method == "GET" else {}

    def sessions(self):
        data = self.api("GET", "/v3/rtspsessions/list")
        items = data.get("items", data if isinstance(data, list) else [])
        known = {item.get("id") for item in items}
        paths = self.api("GET", "/v3/paths/list").get("items", [])
        for path in paths:
            source = path.get("source", {})
            if (source.get("type") in ("rtspSession", "rtspsSession") and source.get("id")
                    and source["id"] not in known):
                items.append({"id": source["id"], "path": path.get("name")})
        return items

    def current(self, path, session_id):
        return any(item.get("path") == path and item.get("id") == session_id for item in self.sessions())

    def register(self, path, epoch, generation, session_id, lease_until):
        with self.db() as db:
            old = db.execute("SELECT * FROM camera_lease WHERE path=?", (path,)).fetchone()
            if old and old["state"] != "CLOSED":
                return {"status": "PATH_BUSY"}
            if old and (epoch < old["epoch"] or generation <= old["generation"]):
                return {"status": "STALE_GENERATION"}
            db.execute("""INSERT INTO camera_lease(path,epoch,generation,session_id,lease_until,state,last_error)
                VALUES(?,?,?,?,?,'ACTIVE','') ON CONFLICT(path) DO UPDATE SET
                epoch=excluded.epoch,generation=excluded.generation,session_id=excluded.session_id,
                lease_until=excluded.lease_until,state='ACTIVE',last_error=''""",
                       (path, epoch, generation, session_id, lease_until))
        return {"status": "REGISTERED"}

    def renew(self, path, epoch, generation, lease_until, now=None):
        now = time.time() if now is None else now
        with self.db() as db:
            row = db.execute("SELECT * FROM camera_lease WHERE path=?", (path,)).fetchone()
            if not row or row["state"] != "ACTIVE" or (row["epoch"], row["generation"]) != (epoch, generation):
                return {"status": "STALE_NOOP"}
            if now >= row["lease_until"] or lease_until <= row["lease_until"] or lease_until > now + 90:
                return {"status": "RENEW_REJECTED"}
            db.execute("UPDATE camera_lease SET lease_until=? WHERE path=?", (lease_until, path))
        return {"status": "RENEWED", "lease_until": lease_until}

    def revoke(self, path, epoch, generation):
        with self.db() as db:
            cur = db.execute("UPDATE camera_lease SET state='REVOKED' WHERE path=? AND epoch=? AND generation=? AND state='ACTIVE'",
                             (path, epoch, generation))
            return {"status": "REVOKE_QUEUED" if cur.rowcount == 1 else "STALE_NOOP"}

    def terminate(self, row, *, expected_epoch, expected_generation, expected_session_id, now):
        if (row["epoch"], row["generation"], row["session_id"]) != (
            expected_epoch, expected_generation, expected_session_id
        ):
            return "STALE_NOOP"
        if row["state"] == "ACTIVE" and now < row["lease_until"]:
            return "LEASE_ACTIVE"
        try:
            present = self.current(row["path"], row["session_id"])
            if present:
                try:
                    self.api("POST", "/v3/rtsp/sessions/kick/" + row["session_id"])
                except OSError as exc:
                    if "404" not in str(exc):
                        raise
                    self.api("POST", "/v3/rtspsessions/kick/" + row["session_id"])
                if self.current(row["path"], row["session_id"]):
                    return "KICK_PENDING"
            with self.db() as db:
                db.execute("UPDATE camera_lease SET state='CLOSED',last_error='' WHERE path=? AND epoch=? AND generation=? AND session_id=?",
                           (row["path"], row["epoch"], row["generation"], row["session_id"]))
            return "CLOSED"
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            with self.db() as db:
                db.execute("UPDATE camera_lease SET last_error=? WHERE path=? AND epoch=? AND generation=? AND session_id=?",
                           ((str(exc) or type(exc).__name__)[:120], row["path"], row["epoch"], row["generation"], row["session_id"]))
            return "RETRY_PENDING"

    def command(self, operation, args):
        if operation == "register":
            return self.register(args["path"], int(args["epoch"]), int(args["generation"]),
                                 args["session_id"], float(args["lease_until"]))
        if operation == "renew":
            return self.renew(args["path"], int(args["epoch"]), int(args["generation"]),
                              float(args["lease_until"]))
        if operation == "revoke":
            return self.revoke(args["path"], int(args["epoch"]), int(args["generation"]))
        with self.db() as db:
            row = db.execute("SELECT * FROM camera_lease WHERE path=?", (args["path"],)).fetchone()
        if not row:
            return {"status": "NO_OWNER"}
        if operation == "get":
            return dict(row)
        if operation == "terminate":
            status = self.terminate(row, expected_epoch=int(args["epoch"]),
                                    expected_generation=int(args["generation"]),
                                    expected_session_id=args["session_id"], now=time.time())
            return {"status": status}
        if operation == "reconcile":
            if row["state"] == "ACTIVE" and time.time() < row["lease_until"]:
                return {"status": "LEASE_ACTIVE"}
            status = self.terminate(row, expected_epoch=row["epoch"],
                                    expected_generation=row["generation"],
                                    expected_session_id=row["session_id"], now=time.time())
            return {"status": status}
        raise ValueError("unsupported operation")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True)
    parser.add_argument("--fail-api", action="store_true")
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--path")
    parser.add_argument("--interval", type=float, default=2.0)
    parser.add_argument("operation")
    opts = parser.parse_args()
    reconciler = Reconciler(opts.db, fail_api=opts.fail_api)
    if opts.watch:
        if not opts.path or opts.interval < 0.1:
            parser.error("--watch requires --path and an interval of at least 0.1 seconds")
        while True:
            try:
                result = reconciler.command("reconcile", {"path": opts.path})
            except Exception as exc:  # worker boundary: retain durable pending state and retry next poll
                result = {"status": "RETRY_PENDING", "error_type": type(exc).__name__}
            if result.get("status") != "LEASE_ACTIVE":
                print(json.dumps(result, sort_keys=True), flush=True)
                if result.get("status") == "CLOSED":
                    return
            time.sleep(opts.interval)
    request = json.load(sys.stdin)
    try:
        result = reconciler.command(opts.operation, request)
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        result = {"status": "ERROR", "error_type": type(exc).__name__}
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
