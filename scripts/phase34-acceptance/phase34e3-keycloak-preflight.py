#!/usr/bin/env python3
"""Provision E.3's synthetic OIDC fixture and preflight it through Camera Service."""

from __future__ import annotations

import base64
import json
import os
import pathlib
import re
import subprocess
import urllib.parse


PROJECT = os.environ["ACCEPTANCE_PROJECT"]
KEYCLOAK = f"{PROJECT}-keycloak-1"
CAMERA = f"{PROJECT}-camera-service-1"
POSTGRES = f"{PROJECT}-postgres-1"
CLIENT_ID = "phase34c3-acceptance-cli"
USERNAME = "e3-owner"
USER_ID = "d3400000-0000-4000-8000-000000000004"
USER_ROW_ID = "c3400000-0000-4000-8000-000000000003"
TENANTS = {
    "A": "a3400000-0000-4000-8000-000000000001",
    "B": "b3400000-0000-4000-8000-000000000002",
}
ISSUER = os.environ.get("ACCEPTANCE_EXPECTED_ISSUER", "http://localhost:18181/realms/streaming")
TOKEN_FILE = pathlib.Path(os.environ["ACCEPTANCE_TOKEN_FILE"])
SUBJECT_FILE = pathlib.Path(os.environ["ACCEPTANCE_SUBJECT_FILE"])
KCADM = "/opt/keycloak/bin/kcadm.sh"


def run(args: list[str], *, input_text: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(args, input=input_text, capture_output=True, text=True, check=False)


def kcadm(*args: str) -> subprocess.CompletedProcess:
    return run(["docker", "exec", KEYCLOAK, KCADM, *args])


def require(result: subprocess.CompletedProcess, label: str) -> None:
    if result.returncode:
        raise RuntimeError(f"{label} failed")


def ensure_client() -> None:
    found = kcadm("get", "clients", "-r", "streaming", "-q", f"clientId={CLIENT_ID}")
    require(found, "acceptance-client lookup")
    clients = json.loads(found.stdout)
    fields = ["-s", "enabled=true", "-s", "protocol=openid-connect", "-s", "publicClient=true",
              "-s", "standardFlowEnabled=false", "-s", "directAccessGrantsEnabled=true",
              "-s", "serviceAccountsEnabled=false",
              "-s", 'defaultClientScopes=["streaming-basic","streaming-api-audience"]']
    if clients:
        client_uuid = clients[0]["id"]
        result = kcadm("update", f"clients/{client_uuid}", "-r", "streaming", *fields)
    else:
        result = kcadm("create", "clients", "-r", "streaming", "-s", f"clientId={CLIENT_ID}",
                       "-s", "name=Phase 3.4E.3 isolated acceptance client", *fields)
    require(result, "acceptance-client provisioning")


def ensure_user() -> None:
    found = kcadm("get", "users", "-r", "streaming", "-q", f"username={USERNAME}")
    require(found, "acceptance-user lookup")
    users = json.loads(found.stdout)
    if users:
        user_uuid = users[0]["id"]
        result = kcadm("update", f"users/{user_uuid}", "-r", "streaming",
                       "-s", "enabled=true", "-s", "email=e3-owner@example.invalid",
                       "-s", "emailVerified=true", "-s", "firstName=E3", "-s", "lastName=Owner")
        require(result, "acceptance-user update")
    else:
        result = kcadm("create", "users", "-r", "streaming", "-s", f"id={USER_ID}",
                       "-s", f"username={USERNAME}", "-s", "enabled=true",
                       "-s", "email=e3-owner@example.invalid", "-s", "emailVerified=true",
                       "-s", "firstName=E3", "-s", "lastName=Owner")
        require(result, "acceptance-user creation")
    password = os.environ["ACCEPTANCE_USER_PASSWORD"]
    reset = run(["docker", "exec", "-e", "E3_ACCEPTANCE_PASSWORD=" + password, KEYCLOAK, "sh", "-lc",
                 f"{KCADM} set-password -r streaming --username {USERNAME} --new-password \"$E3_ACCEPTANCE_PASSWORD\""])
    require(reset, "acceptance-user password setup")


def issue_token() -> tuple[str, dict]:
    form = urllib.parse.urlencode({
        "client_id": CLIENT_ID,
        "grant_type": "password",
        "username": USERNAME,
        "password": os.environ["ACCEPTANCE_USER_PASSWORD"],
        "scope": "openid",
    })
    command = ["docker", "exec", "-i", CAMERA, "curl", "--silent", "--show-error", "--fail-with-body",
               "-X", "POST", "-H", "Content-Type: application/x-www-form-urlencoded",
               "--data-binary", "@-", "http://keycloak:8080/realms/streaming/protocol/openid-connect/token"]
    result = run(command, input_text=form)
    require(result, "application-token issue")
    response = json.loads(result.stdout)
    token = response.get("access_token")
    if not token:
        raise RuntimeError("application-token response omitted access token")
    segment = token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))
    audience = claims.get("aud", [])
    audience = [audience] if isinstance(audience, str) else audience
    if claims.get("iss") != ISSUER or "streaming-api" not in audience:
        raise RuntimeError("application token issuer/audience claims did not match")
    if claims.get("email_verified") is not True or not re.fullmatch(r"[0-9a-fA-F-]{36}", claims.get("sub", "")):
        raise RuntimeError("application token identity claims did not match")
    return token, claims


def bind_identity_subject(subject: str) -> None:
    sql = ("UPDATE identity.users SET subject='" + subject + "' "
           "WHERE id='" + USER_ROW_ID + "' AND issuer='" + ISSUER + "';")
    result = run(["docker", "exec", POSTGRES, "psql", "-U", "postgres", "-d", "streaming",
                  "-v", "ON_ERROR_STOP=1", "-Atc", sql])
    require(result, "synthetic identity subject binding")
    if result.stdout.strip() != "UPDATE 1":
        raise RuntimeError("synthetic identity owner row was not updated exactly once")


def preflight_camera_api(token: str) -> None:
    for tenant_name, tenant_id in TENANTS.items():
        config = ("silent\nshow-error\nurl = \"http://camera-service:8091/api/cameras\"\n"
                  f"header = \"Authorization: Bearer {token}\"\n"
                  f"header = \"X-Tenant-ID: {tenant_id}\"\n"
                  "write-out = \"\\n__HTTP:%{http_code}\\n\"\n")
        result = run(["docker", "exec", "-i", CAMERA, "curl", "--config", "-"], input_text=config)
        require(result, f"Camera API tenant {tenant_name} auth preflight")
        status = result.stdout.rsplit("__HTTP:", 1)[-1].strip() if "__HTTP:" in result.stdout else ""
        if status != "200":
            raise RuntimeError(f"Camera API tenant {tenant_name} preflight returned HTTP {status or 'unknown'}")


def main() -> None:
    login = run(["docker", "exec", KEYCLOAK, "sh", "-lc",
                 f"{KCADM} config credentials --server http://localhost:8080 --realm master "
                 "--user \"$KC_BOOTSTRAP_ADMIN_USERNAME\" --password \"$KC_BOOTSTRAP_ADMIN_PASSWORD\""])
    require(login, "Keycloak admin CLI login")
    ensure_client()
    ensure_user()
    token, claims = issue_token()
    bind_identity_subject(claims["sub"])
    preflight_camera_api(token)
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(token + "\n")
    TOKEN_FILE.chmod(0o600)
    SUBJECT_FILE.write_text(claims["sub"] + "\n")
    SUBJECT_FILE.chmod(0o600)
    subject_binding = "seed-id" if claims["sub"] == USER_ID else "updated-to-authenticated-subject"
    print(f"OIDC_PREFLIGHT_PASS issuer audience email_verified; tenant_api=A:200,B:200; subject={subject_binding}")


if __name__ == "__main__":
    main()
