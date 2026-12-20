#!/usr/bin/env python3
"""Idempotently provision the Prometheus OAuth client in a named Compose Keycloak."""

import argparse
import json
import subprocess
import sys
from pathlib import Path


CLIENT_ID = "streaming-prometheus"
REALM = "streaming"
KCADM = "/opt/keycloak/bin/kcadm.sh"
REQUIRED_SCOPE = "streaming-api-audience"
REQUIRED_AUDIENCE = "streaming-api"


def client_representation(secret: str) -> dict:
    return {
        "clientId": CLIENT_ID,
        "name": "Streaming Prometheus metrics scraper",
        "enabled": True,
        "protocol": "openid-connect",
        "publicClient": False,
        "clientAuthenticatorType": "client-secret",
        "secret": secret,
        "serviceAccountsEnabled": True,
        "standardFlowEnabled": False,
        "implicitFlowEnabled": False,
        "directAccessGrantsEnabled": False,
        "authorizationServicesEnabled": False,
        "defaultClientScopes": [REQUIRED_SCOPE],
        "optionalClientScopes": [],
    }


def docker(args: list[str], *, input_bytes: bytes | None = None) -> bytes:
    result = subprocess.run(["docker", *args], input=input_bytes, capture_output=True,
                            check=False, timeout=45)
    if result.returncode:
        # Never relay kcadm output: it can contain representations or credentials.
        raise RuntimeError("selected Keycloak Admin API operation failed")
    return result.stdout


def exec_kcadm_for(keycloak_container: str, *args: str) -> bytes:
    # The JSON staging file is populated only for create and is removed immediately.
    command = ["docker", "exec", keycloak_container, "sh", "-ec",
               "umask 077; /opt/keycloak/bin/kcadm.sh config credentials --server http://localhost:8080 "
               "--realm master --user \"$KC_BOOTSTRAP_ADMIN_USERNAME\" "
               "--password \"$KC_BOOTSTRAP_ADMIN_PASSWORD\" >/dev/null 2>&1; "
               "/opt/keycloak/bin/kcadm.sh \"$@\"", "--", *args]
    result = subprocess.run(command, capture_output=True, check=False, timeout=45)
    if result.returncode:
        raise RuntimeError("isolated Keycloak Admin API operation failed")
    return result.stdout


def validate_target(project_name: str, keycloak_container: str) -> None:
    project = subprocess.run(
        ["docker", "inspect", "--format", '{{ index .Config.Labels "com.docker.compose.project" }}', keycloak_container],
        capture_output=True, text=True, check=False, timeout=15)
    if project.returncode or project.stdout.strip() != project_name:
        raise RuntimeError("refusing to contact a Keycloak container outside the explicitly selected Compose project")


def provision(secret_file: Path, project_name: str, keycloak_container: str) -> str:
    if not project_name.strip() or not keycloak_container.strip():
        raise RuntimeError("an explicit Compose project and Keycloak container are required")
    validate_target(project_name, keycloak_container)
    secret = secret_file.read_text(encoding="utf-8").removesuffix("\n")
    if not secret or secret != secret.strip() or "\n" in secret or "\r" in secret:
        raise RuntimeError("monitoring client secret file must contain one non-empty value")

    clients = json.loads(exec_kcadm_for(keycloak_container, "get", "clients", "-r", REALM, "-q", f"clientId={CLIENT_ID}"))
    if len(clients) > 1:
        raise RuntimeError("multiple clients have the requested clientId")
    created = not clients
    if created:
        payload = (json.dumps(client_representation(secret), separators=(",", ":")) + "\n").encode()
        docker(["exec", "-i", keycloak_container, "sh", "-ec",
                "umask 077; cat > /tmp/streaming-prometheus-client.json; "
                "/opt/keycloak/bin/kcadm.sh config credentials --server http://localhost:8080 "
                "--realm master --user \"$KC_BOOTSTRAP_ADMIN_USERNAME\" "
                "--password \"$KC_BOOTSTRAP_ADMIN_PASSWORD\" >/dev/null 2>&1; "
                "/opt/keycloak/bin/kcadm.sh create clients -r streaming "
                "-f /tmp/streaming-prometheus-client.json >/dev/null; "
                "rm -f /tmp/streaming-prometheus-client.json"], input_bytes=payload)
        clients = json.loads(exec_kcadm_for(keycloak_container, "get", "clients", "-r", REALM, "-q", f"clientId={CLIENT_ID}"))
        if len(clients) != 1:
            raise RuntimeError("created client could not be read back")

    client = clients[0]
    cid = client["id"]
    required = {
        "clientId": CLIENT_ID, "enabled": True, "protocol": "openid-connect",
        "publicClient": False, "clientAuthenticatorType": "client-secret",
        "serviceAccountsEnabled": True, "standardFlowEnabled": False,
        "implicitFlowEnabled": False, "directAccessGrantsEnabled": False,
        "authorizationServicesEnabled": False,
    }
    for key, expected in required.items():
        actual = client.get(key, False if expected is False else None)
        if actual != expected:
            raise RuntimeError(f"existing client has incompatible setting: {key}")

    scopes = set(client.get("defaultClientScopes", []))
    if scopes != {REQUIRED_SCOPE} or client.get("optionalClientScopes", []):
        raise RuntimeError("client default or optional scopes are incompatible")

    registered = json.loads(exec_kcadm_for(keycloak_container, "get", f"clients/{cid}/client-secret", "-r", REALM)).get("value")
    if registered != secret:
        raise RuntimeError("registered client secret does not match the dedicated monitoring secret")

    scope_rows = json.loads(exec_kcadm_for(keycloak_container, "get", "client-scopes", "-r", REALM))
    scope = next((row for row in scope_rows if row.get("name") == REQUIRED_SCOPE), None)
    if not scope:
        raise RuntimeError("required audience client scope is missing")
    mappers = json.loads(exec_kcadm_for(keycloak_container, "get", f"client-scopes/{scope['id']}/protocol-mappers/models", "-r", REALM))
    if not any(m.get("protocolMapper") == "oidc-audience-mapper"
               and m.get("config", {}).get("included.client.audience") == REQUIRED_AUDIENCE
               and m.get("config", {}).get("access.token.claim") == "true" for m in mappers):
        raise RuntimeError("required streaming-api audience mapper is missing")

    # Verify the service account has no realm or client role grants.
    account = json.loads(exec_kcadm_for(keycloak_container, "get", f"clients/{cid}/service-account-user", "-r", REALM))
    roles = json.loads(exec_kcadm_for(keycloak_container, "get", f"users/{account['id']}/role-mappings/realm/composite", "-r", REALM))
    harmless_defaults = {"default-roles-streaming", "offline_access", "uma_authorization"}
    if any(row.get("name") not in harmless_defaults for row in roles):
        raise RuntimeError("service account has unexpected non-default realm role grants")
    if any("admin" in row.get("name", "").lower() or row.get("clientRole") for row in roles):
        raise RuntimeError("service account has administrative or client role grants")
    return "created-and-validated" if created else "existing-client-validated"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-name", required=True, help="exact Docker Compose project label expected on Keycloak")
    parser.add_argument("--keycloak-container", required=True, help="exact Keycloak container name in that project")
    parser.add_argument("--secret-file", required=True, type=Path)
    args = parser.parse_args()
    try:
        print(provision(args.secret_file, args.project_name, args.keycloak_container))
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"provisioning failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
