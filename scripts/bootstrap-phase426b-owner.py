#!/usr/bin/env python3
"""Create the staging realm owner and seed its tenant in the fresh database."""

import json
import argparse
import os
import re
import secrets
import stat
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path


TENANT_ID = "776a1197-d333-4a5a-bcbd-2fb7463b1406"
ISSUER = "https://browser.phase426b.test/realms/streaming"
USERNAME = "phase426b-owner"
KEYCLOAK = "http://127.0.0.1:28181"
POSTGRES_CONTAINER = "phase426b-imac18-2-streaming-postgres-1"


def read_env(path: Path) -> dict[str, str]:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.is_symlink() or stat.S_IMODE(info.st_mode) != 0o600:
        raise ValueError("customer environment must be a regular mode-0600 file")
    return dict(line.split("=", 1) for line in path.read_text().splitlines() if line and "=" in line)


def request(url: str, *, data: bytes | None = None, token: str | None = None) -> tuple[int, bytes]:
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded" if "token" in url else "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("secret_env", type=Path)
    parser.add_argument("config_dir", type=Path)
    parser.add_argument("--username", default=USERNAME)
    parser.add_argument("--state-file", default="owner-bootstrap-credentials.json")
    parser.add_argument("--subject", help="OIDC sub captured from an authenticated browser login")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9._-]{3,64}", args.username):
        parser.error("owner username must be a simple lower-case staging identifier")
    if Path(args.state_file).name != args.state_file or not args.state_file.endswith(".json"):
        parser.error("state filename must be a simple JSON filename")
    env_path, config_dir = args.secret_env, args.config_dir
    email = f"{args.username}@phase426b.test"
    config_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(config_dir, 0o700)
    metadata = config_dir / args.state_file
    if metadata.exists():
        info = metadata.lstat()
        if not stat.S_ISREG(info.st_mode) or metadata.is_symlink() or stat.S_IMODE(info.st_mode) != 0o600:
            raise ValueError("existing owner bootstrap state is not a protected regular file")
        owner = json.loads(metadata.read_text())
    else:
        owner = {"id": str(uuid.uuid4()), "username": args.username, "password": secrets.token_urlsafe(48)}
        fd = os.open(metadata, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as target:
            json.dump(owner, target)
            target.write("\n")

    env = read_env(env_path)
    if owner.get("username") != args.username or not re.fullmatch(r"[0-9a-f-]{36}", owner["id"]):
        raise ValueError("protected owner identity UUID is malformed")
    admin = urllib.parse.urlencode({
        "grant_type": "password", "client_id": "admin-cli",
        "username": env["KEYCLOAK_ADMIN_USERNAME"], "password": env["KEYCLOAK_ADMIN_PASSWORD"],
    }).encode()
    status, body = request(KEYCLOAK + "/realms/master/protocol/openid-connect/token", data=admin)
    if status != 200:
        raise RuntimeError(f"Keycloak administrative authentication failed with HTTP {status}")
    token = json.loads(body)["access_token"]
    query = urllib.parse.urlencode({"username": args.username, "exact": "true"})
    status, body = request(KEYCLOAK + "/admin/realms/streaming/users?" + query, token=token)
    if status != 200:
        raise RuntimeError(f"Keycloak user lookup failed with HTTP {status}")
    users = json.loads(body)
    if users:
        if (len(users) != 1 or users[0].get("email") != email
                or users[0].get("enabled") is not True):
            raise ValueError("existing staging owner does not match protected bootstrap state")
    else:
        payload = {
            "id": owner["id"], "username": args.username, "enabled": True,
            "email": email, "emailVerified": True,
            "firstName": "Phase 4.2B", "lastName": "Staging Owner",
            "credentials": [{"type": "password", "value": owner["password"], "temporary": False}],
        }
        status, _ = request(KEYCLOAK + "/admin/realms/streaming/users", data=json.dumps(payload).encode(), token=token)
        if status != 201:
            raise RuntimeError(f"Keycloak owner creation failed with HTTP {status}")

    subject = args.subject or ""
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", subject):
        raise ValueError("authenticated browser OIDC sub must be supplied as a UUID")

    sql = f"""
BEGIN;
INSERT INTO identity.tenants (id, slug, display_name, status)
VALUES ('{TENANT_ID}'::uuid, 'phase426b-customer', 'Phase 4.2B Customer Staging', 'ACTIVE')
ON CONFLICT (id) DO NOTHING;
INSERT INTO identity.tenant_quota_assignments (tenant_id, plan_code)
VALUES ('{TENANT_ID}'::uuid, 'PRO')
ON CONFLICT (tenant_id) DO NOTHING;
WITH principal AS (
  INSERT INTO identity.users (id, issuer, subject, email, email_verified, display_name)
  VALUES (gen_random_uuid(), '{ISSUER}', '{subject}', '{email}', TRUE, 'Phase 4.2B Staging Owner')
  ON CONFLICT (issuer, subject) DO UPDATE
    SET email=EXCLUDED.email, email_verified=TRUE, display_name=EXCLUDED.display_name, updated_at=now()
  RETURNING id
)
INSERT INTO identity.tenant_memberships (tenant_id, user_id, role_code, status)
SELECT '{TENANT_ID}'::uuid, id, 'OWNER', 'ACTIVE' FROM principal
ON CONFLICT (tenant_id, user_id) DO UPDATE SET role_code='OWNER', status='ACTIVE', updated_at=now();
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM identity.users WHERE issuer='{ISSUER}' AND subject='{subject}' AND email='{email}' AND enabled=TRUE) THEN
    RAISE EXCEPTION 'staging owner identity does not match the authenticated subject';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM identity.tenants WHERE id='{TENANT_ID}'::uuid AND status='ACTIVE') THEN
    RAISE EXCEPTION 'Gateway registry tenant is not an active database tenant';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM identity.tenant_memberships m JOIN identity.users u ON u.id=m.user_id WHERE m.tenant_id='{TENANT_ID}'::uuid AND u.issuer='{ISSUER}' AND u.subject='{subject}' AND m.role_code='OWNER' AND m.status='ACTIVE') THEN
    RAISE EXCEPTION 'staging tenant owner membership was not established';
  END IF;
END $$;
COMMIT;
"""
    result = subprocess.run([
        "docker", "exec", "-i", POSTGRES_CONTAINER, "psql", "-X", "-v", "ON_ERROR_STOP=1",
        "-U", "streaming_admin", "-d", "streaming",
    ], input=sql, text=True, capture_output=True, check=False,
        env={**os.environ, "PGPASSWORD": env["STREAMING_DB_ADMIN_PASSWORD"]})
    if result.returncode:
        raise RuntimeError("tenant identity seed failed; database output suppressed")
    print(f"Gateway tenant verified and authenticated owner provisioned: tenant={TENANT_ID}; credentials are in protected mode-0600 state")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, json.JSONDecodeError, RuntimeError) as error:
        print(f"Phase 4.2B owner bootstrap failed: {error}", file=sys.stderr)
        raise SystemExit(1)
