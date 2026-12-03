#!/usr/bin/env python3
"""Isolated production-mode Keycloak + browser login through the TLS edge."""

from __future__ import annotations

import json
import http.client
import os
import pathlib
import secrets
import socket
import subprocess
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROJECT = os.environ.get("PHASE37B_ACCEPTANCE_PROJECT", "phase37b-oidc-20261203t")
STATE = pathlib.Path(os.environ.get("PHASE37B_ACCEPTANCE_STATE_DIR",
                                   "/tmp/phase37b-oidc-20261203t"))
KC_PORT = int(os.environ.get("PHASE37B_KEYCLOAK_PORT", "28180"))
EDGE_PORT = int(os.environ.get("PHASE37B_EDGE_PORT", "28443"))
PLAYER_PORT = int(os.environ.get("PHASE37B_PLAYER_PORT", "25173"))


def run(args: list[str], *, check: bool = True, timeout: int = 90,
        capture: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(args, check=check, timeout=timeout,
                          stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                          stderr=subprocess.PIPE if capture else subprocess.DEVNULL,
                          text=True)


def assert_unused() -> None:
    if STATE.exists():
        raise RuntimeError(f"refusing to reuse acceptance state directory {STATE}")
    resources = run(["docker", "ps", "-aq", "--filter",
                     f"label=com.docker.compose.project={PROJECT}"], capture=True)
    if resources.stdout.strip():
        raise RuntimeError(f"refusing to adopt existing Compose project {PROJECT}")
    networks = run(["docker", "network", "ls", "-q", "--filter", f"name=^{PROJECT}_default$"], capture=True)
    if networks.stdout.strip():
        raise RuntimeError(f"refusing to reuse existing Compose network for {PROJECT}")
    for port in (KC_PORT, EDGE_PORT, PLAYER_PORT):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))


def write_private(path: pathlib.Path, value: str) -> None:
    path.write_text(value, encoding="utf-8")
    path.chmod(0o600)


def wait_for_keycloak() -> None:
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        connection = http.client.HTTPConnection("127.0.0.1", KC_PORT, timeout=3)
        try:
            connection.request("GET", "/realms/streaming/.well-known/openid-configuration",
                               headers={"Host": f"id.example.invalid:{EDGE_PORT}",
                                        "X-Forwarded-Host": f"id.example.invalid:{EDGE_PORT}",
                                        "X-Forwarded-Proto": "https",
                                        "X-Forwarded-Port": str(EDGE_PORT)})
            response = connection.getresponse()
            if response.status in (200, 301, 302, 307, 308):
                return
        except OSError:
            pass
        finally:
            connection.close()
        time.sleep(2)
    raise RuntimeError("production Keycloak listener did not become ready")


def main() -> None:
    assert_unused()
    STATE.mkdir(mode=0o700, parents=True)
    STATE.chmod(0o700)
    password = secrets.token_urlsafe(28)
    db_password = secrets.token_urlsafe(28)
    username = "phase37b-browser"
    user_password = secrets.token_urlsafe(20)

    realm = json.loads((ROOT / "docker/keycloak/realm-streaming-dev.json").read_text())
    realm["sslRequired"] = "external"
    origin = f"https://watch.example.invalid:{EDGE_PORT}"
    realm["clients"] = [
        ({**client,
          "redirectUris": [f"{origin}/", f"{origin}/watch/*"],
          "webOrigins": [origin]}
         if client.get("clientId") == "streaming-vue" else client)
        for client in realm["clients"]
    ]
    realm["users"] = [{
        "username": username,
        "enabled": True,
        "firstName": "Synthetic",
        "lastName": "Viewer",
        "email": "phase37b-browser@example.invalid",
        "emailVerified": True,
        "credentials": [{"type": "password", "value": user_password,
                         "temporary": False}],
    }]
    write_private(STATE / "realm-streaming.json", json.dumps(realm, indent=2) + "\n")

    env = {
        "KC_DB_PASSWORD": db_password,
        "KC_ADMIN_PASSWORD": password,
        "KC_PORT": str(KC_PORT),
        "KEYCLOAK_REALM_FILE": str(STATE / "realm-streaming.json"),
    }
    write_private(STATE / "compose.env", "\n".join(f"{key}={value}" for key, value in env.items()) + "\n")
    compose = f'''services:
  keycloak-postgres:
    image: postgres:16.13-alpine
    environment:
      POSTGRES_DB: keycloak
      POSTGRES_USER: keycloak
      POSTGRES_PASSWORD: ${{KC_DB_PASSWORD}}
    tmpfs:
      - /var/lib/postgresql/data:size=512m
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U keycloak -d keycloak"]
      interval: 2s
      timeout: 2s
      retries: 40
  keycloak:
    image: quay.io/keycloak/keycloak:26.8.2
    command: ["start", "--import-realm"]
    environment:
      KC_DB: postgres
      KC_DB_URL: jdbc:postgresql://keycloak-postgres:5432/keycloak
      KC_DB_USERNAME: keycloak
      KC_DB_PASSWORD: ${{KC_DB_PASSWORD}}
      KC_BOOTSTRAP_ADMIN_USERNAME: phase37b-admin
      KC_BOOTSTRAP_ADMIN_PASSWORD: ${{KC_ADMIN_PASSWORD}}
      KC_HTTP_ENABLED: "true"
      KC_HOSTNAME: https://id.example.invalid:{EDGE_PORT}
      KC_HOSTNAME_STRICT: "true"
      KC_PROXY_HEADERS: xforwarded
      KC_PROXY_TRUSTED_ADDRESSES: 10.254.54.1/32
      KC_HEALTH_ENABLED: "true"
    volumes:
      - ${{KEYCLOAK_REALM_FILE}}:/opt/keycloak/data/import/realm-streaming.json:ro
    ports:
      - "127.0.0.1:${{KC_PORT}}:8080"
    depends_on:
      keycloak-postgres:
        condition: service_healthy
networks:
  default:
    ipam:
      config:
        - subnet: 10.254.54.0/24
'''
    write_private(STATE / "compose.yml", compose)

    vite = f'''import vue from {json.dumps((ROOT / "frontend/node_modules/@vitejs/plugin-vue/dist/index.mjs").as_uri())};
export default {{
  plugins: [vue()],
  server: {{ host: "127.0.0.1", port: {PLAYER_PORT}, strictPort: true, allowedHosts: ["watch.example.invalid"] }},
  resolve: {{ alias: {{ "@": {json.dumps(str(ROOT / "frontend/src"))} }} }}
}};
'''
    write_private(STATE / "vite.config.mjs", vite)
    player_log = (STATE / "vite.log").open("w", encoding="utf-8")
    player_env = os.environ.copy()
    player_env.update({
        "VITE_API_URL": f"https://api.example.invalid:{EDGE_PORT}/api",
        "VITE_AUTH_MODE": "oidc",
        "VITE_OIDC_ISSUER_URI": f"https://id.example.invalid:{EDGE_PORT}/realms/streaming",
        "VITE_OIDC_CLIENT_ID": "streaming-vue",
        "VITE_OIDC_REALM": "streaming",
        "VITE_OIDC_REDIRECT_URI": f"{origin}/",
    })
    player = subprocess.Popen(["npm", "run", "dev", "--", "--config",
                               str(STATE / "vite.config.mjs")],
                              cwd=ROOT / "frontend", env=player_env,
                              stdout=player_log, stderr=subprocess.STDOUT)
    stack_up = False
    try:
        run(["docker", "compose", "--project-name", PROJECT,
             "--env-file", str(STATE / "compose.env"),
             "-f", str(STATE / "compose.yml"), "up", "-d"], timeout=150)
        stack_up = True
        try:
            wait_for_keycloak()
        except Exception:
            diagnostic = run(["docker", "compose", "--project-name", PROJECT,
                              "--env-file", str(STATE / "compose.env"),
                              "-f", str(STATE / "compose.yml"), "logs", "--tail", "100", "keycloak"],
                             check=False, capture=True).stdout
            write_private(STATE / "keycloak-startup.log", diagnostic)
            raise
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if player.poll() is not None:
                raise RuntimeError("Vite player exited; see isolated vite.log")
            try:
                with socket.create_connection(("127.0.0.1", PLAYER_PORT), timeout=1):
                    break
            except OSError:
                time.sleep(0.5)
        else:
            raise RuntimeError("Vite player did not become ready")

        edge_env = os.environ.copy()
        edge_env.update({
            "PHASE37B_EDGE_PORT": str(EDGE_PORT),
            "PHASE37B_KEYCLOAK_UPSTREAM": str(KC_PORT),
            "PHASE37B_PLAYER_UPSTREAM": str(PLAYER_PORT),
            "PHASE37B_BROWSER_OIDC": "1",
            "PHASE37B_OIDC_USERNAME": username,
            "PHASE37B_OIDC_PASSWORD": user_password,
        })
        result = subprocess.run(["python3", str(ROOT / "scripts/phase37b-edge-smoke.py")],
                                cwd=ROOT, env=edge_env, check=False, timeout=90,
                                capture_output=True, text=True)
        write_private(STATE / "edge-acceptance.log", result.stdout + result.stderr)
        if result.returncode:
            raise RuntimeError("edge/browser acceptance failed; protected output is in edge-acceptance.log")
        for line in result.stdout.splitlines():
            print(line)
        print(json.dumps({
            "result": "PASS",
            "project": PROJECT,
            "state_dir": str(STATE),
            "keycloak_mode": "production start --import-realm",
            "keycloak_import": "HTTPS external realm; exact browser redirect and origin",
            "postgres_data": "tmpfs",
        }, sort_keys=True))
    finally:
        player.terminate()
        try:
            player.wait(timeout=10)
        except subprocess.TimeoutExpired:
            player.kill()
        player_log.close()
        if stack_up:
            run(["docker", "compose", "--project-name", PROJECT,
                 "--env-file", str(STATE / "compose.env"),
                 "-f", str(STATE / "compose.yml"), "down"], timeout=120, check=False)


if __name__ == "__main__":
    main()
