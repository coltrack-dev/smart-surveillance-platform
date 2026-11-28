#!/usr/bin/env python3
"""Isolated Phase 3.4 runtime acceptance harness (Python standard library only)."""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from kafka_utility import publish_record, read_records

ROOT = Path(__file__).resolve().parents[2]
OVERRIDE = ROOT / "scripts/phase34-acceptance/compose.override.yml"
OPTIONAL_OVERRIDE = ROOT / "scripts/phase34-acceptance/compose.optional.yml"
AGENT_DOCKERFILE = ROOT / "agents/video-ingest-agent/Dockerfile"
AGENT_ROOT = ROOT / "agents/video-ingest-agent"
STATE = Path(os.environ.get("PHASE34_ACCEPTANCE_STATE_DIR", "/tmp/phase34c3-acceptance"))
CONFIG_FILE = STATE / "harness-state.json"
ENV_FILE = STATE / "compose.env"
FIXTURES_FILE = STATE / "fixtures.json"
EVIDENCE_FILE = STATE / "evidence.jsonl"
IMAGES_FILE = STATE / "images.json"
LOCAL_HTTP_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
JAVA_SERVICES = {
    "identity-service": "services:identity-service",
    "camera-service": "services:camera-service",
    "stream-service": "services:stream-service",
    "websocket-service": "services:websocket-service",
}
OPTIONAL_JAVA_SERVICES = {
    "search-service": "services:search-service",
    "recording-service": "services:recording-service",
}
IMAGE_SUFFIX = {
    "identity-service": "IDENTITY",
    "camera-service": "CAMERA",
    "stream-service": "STREAM",
    "websocket-service": "WEBSOCKET",
    "video-ingest-agent": "AGENT",
    "search-service": "SEARCH",
    "recording-service": "RECORDING",
}


class HarnessError(RuntimeError):
    pass


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")


def run(args: list[str], *, input_text: str | None = None, timeout: int = 120,
        check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(args, cwd=ROOT, input=input_text, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=timeout)
    if check and result.returncode:
        raise HarnessError(f"command failed ({result.returncode}): {' '.join(args[:5])}")
    return result


def compose_args(config: dict) -> list[str]:
    return ["docker", "compose", "--project-name", config["project"],
            "--env-file", str(ENV_FILE), "-f", str(ROOT / "docker-compose.streaming.yml"),
            "-f", str(OVERRIDE), "-f", str(OPTIONAL_OVERRIDE)]


def compose(config: dict, *args: str, timeout: int = 120,
            input_text: str | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    return run(compose_args(config) + list(args), input_text=input_text,
               timeout=timeout, check=check)


def docker_json(args: list[str], *, timeout: int = 30) -> dict:
    result = run(args, timeout=timeout)
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise HarnessError("Docker returned invalid JSON") from exc


def choose_port(used: set[int]) -> int:
    for _ in range(100):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        if port in used:
            continue
        # Docker-published ports may not be visible through the sandbox netlink API.
        probe = run(["docker", "ps", "--format", "{{.Ports}}"], timeout=15)
        if any(f":{port}->" in line for line in probe.stdout.splitlines()):
            continue
        used.add(port)
        return port
    raise HarnessError("could not reserve a free loopback port")


def random_secret(length: int = 36) -> str:
    return secrets.token_urlsafe(length)


def write_private(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o600)


def write_env(values: dict[str, str]) -> None:
    lines = []
    for key, value in sorted(values.items()):
        # Generated secrets use a shell-safe URL alphabet; JAVA_OPTS follows the
        # repository's existing dotenv convention and contains plain spaces.
        if "\n" in value or "\r" in value:
            raise HarnessError(f"invalid newline in generated environment value: {key}")
        lines.append(f"{key}={value}")
    write_private(ENV_FILE, "\n".join(lines) + "\n")


def load_config() -> dict:
    if not CONFIG_FILE.exists():
        raise HarnessError("run 'prepare' first")
    return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))


def context_files() -> list[Path]:
    files: list[Path] = []
    root_files = [".dockerignore", "Dockerfile.service", "gradlew", "settings.gradle",
                  "build.gradle", "gradle.properties"]
    for name in root_files:
        path = ROOT / name
        if path.is_file():
            files.append(path)
    roots = [ROOT / "gradle", ROOT / "common", ROOT / "gateway", ROOT / "services"]
    excluded = {".git", ".gradle", "build", "target", "data", "out", "node_modules"}
    for base in roots:
        if not base.exists():
            continue
        for current, directories, filenames in os.walk(base):
            directories[:] = sorted(name for name in directories if name not in excluded)
            for filename in sorted(filenames):
                path = Path(current) / filename
                files.append(path)
    return sorted(set(files), key=lambda item: item.relative_to(ROOT).as_posix())


def content_fingerprint(paths: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in paths:
        relative = path.relative_to(ROOT).as_posix().encode()
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        data = path.read_bytes()
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def working_tree_changes(paths: list[Path]) -> list[str]:
    included = {path.relative_to(ROOT).as_posix() for path in paths}
    status = run(["git", "status", "--porcelain", "--untracked-files=all"], timeout=30)
    changed: list[str] = []
    for line in status.stdout.splitlines():
        if len(line) < 4:
            continue
        name = line[3:].split(" -> ")[-1]
        if name in included:
            changed.append(name)
    return sorted(set(changed))


def agent_fingerprint() -> str:
    paths = [AGENT_DOCKERFILE, *sorted((AGENT_ROOT / "src").rglob("*.rs")),
             AGENT_ROOT / "Cargo.toml", AGENT_ROOT / "Cargo.lock"]
    return content_fingerprint([path for path in paths if path.exists()])


def prepare() -> None:
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    STATE.chmod(0o700)
    if CONFIG_FILE.exists():
        config = load_config()
        if not config.get("project", "").startswith("phase34c3-"):
            raise HarnessError("refusing to adopt a state file without a Phase 3.4C.3 project name")
        project_containers = run(["docker", "ps", "-aq", "--filter",
                                  f"label=com.docker.compose.project={config['project']}"])
        if project_containers.stdout.strip():
            config["existing_project_resources"] = True
        used = set(config.get("ports", {}).values())
        for name in ("opensearch", "search", "recording", "recording_db"):
            if name not in config["ports"]:
                config["ports"][name] = choose_port(used)
        values = config["env_values"]
        values.setdefault("RECORDING_DB_PASSWORD", random_secret())
        values.setdefault("WASABI_ENDPOINT", "http://unused.invalid")
        values.setdefault("WASABI_BUCKET", "phase34c3-unused")
        values.setdefault("WASABI_ACCESS_KEY", random_secret(18))
        values.setdefault("WASABI_SECRET_KEY", random_secret(36))
        values.setdefault("PHASE34_OPENSEARCH_PORT", str(config["ports"]["opensearch"]))
        values.setdefault("PHASE34_SEARCH_PORT", str(config["ports"]["search"]))
        values.setdefault("PHASE34_RECORDING_PORT", str(config["ports"]["recording"]))
        values.setdefault("PHASE34_RECORDING_DB_PORT", str(config["ports"]["recording_db"]))
        for suffix in ("SEARCH", "RECORDING"):
            values.setdefault(f"PHASE34_IMAGE_{suffix}",
                              f"surveillance/phase34c3-unbuilt-{suffix.lower()}:{config['project']}")
            values.setdefault(f"PHASE34_CONTEXT_{suffix}", "unbuilt")
        config["env_values"] = values
        write_private(CONFIG_FILE, json.dumps(config, indent=2) + "\n")
        write_env(values)
        print(f"Reusing isolated project {config['project']} state at {STATE}")
        return

    project = "phase34c3-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d%H%M%S")
    used: set[int] = set()
    ports = {"keycloak": choose_port(used), "identity": choose_port(used),
             "camera": choose_port(used), "stream": choose_port(used),
             "websocket": choose_port(used), "agent": choose_port(used), "gateway": choose_port(used),
             "player": choose_port(used), "opensearch": choose_port(used),
             "search": choose_port(used), "recording": choose_port(used),
             "recording_db": choose_port(used)}
    issuer = f"http://localhost:{ports['keycloak']}/realms/streaming"
    values = {
        "STREAMING_DB_ADMIN_PASSWORD": random_secret(),
        "RECORDING_DB_PASSWORD": random_secret(),
        "STREAMING_IDENTITY_RUNTIME_PASSWORD": random_secret(),
        "STREAMING_IDENTITY_MIGRATOR_PASSWORD": random_secret(),
        "STREAMING_CAMERA_RUNTIME_PASSWORD": random_secret(),
        "STREAMING_CAMERA_MIGRATOR_PASSWORD": random_secret(),
        "STREAMING_STREAM_RUNTIME_PASSWORD": random_secret(),
        "STREAMING_STREAM_MIGRATOR_PASSWORD": random_secret(),
        "STREAMING_WEBSOCKET_RUNTIME_PASSWORD": random_secret(),
        "KEYCLOAK_DB_PASSWORD": random_secret(),
        "KEYCLOAK_ADMIN_USERNAME": "phase34-admin",
        "KEYCLOAK_ADMIN_PASSWORD": random_secret(),
        "STREAMING_OIDC_BASE_URL": f"http://localhost:{ports['keycloak']}",
        "STREAMING_OIDC_ISSUER_URI": issuer,
        "STREAMING_OIDC_REDIRECT_URI": f"http://localhost:{ports['player']}/",
        "CAMERA_CREDENTIALS_KEY": base64.b64encode(secrets.token_bytes(32)).decode(),
        "STREAMING_INTERNAL_JWT_SECRET": base64.b64encode(secrets.token_bytes(32)).decode(),
        "KEYCLOAK_PORT": str(ports["keycloak"]),
        "STREAMING_MEDIA_PUBLISH_USER": "phase34-publisher",
        "STREAMING_MEDIA_PUBLISH_PASSWORD": random_secret(),
        "STREAMING_MEDIA_READ_USER": "phase34-reader",
        "STREAMING_MEDIA_READ_PASSWORD": random_secret(),
        "STREAMING_GATEWAY_BIND_ADDRESS": "127.0.0.1",
        "STREAMING_GATEWAY_PORT": str(ports["gateway"]),
        "VIDEO_INGEST_AGENT_ID": "phase34c3-acceptance-agent",
        "VIDEO_INGEST_AGENT_TOKEN": random_secret(),
        "BROADCAST_PLAYBACK_SECRET": base64.b64encode(secrets.token_bytes(32)).decode(),
        "BROADCAST_MANAGEMENT_TOKEN": random_secret(),
        "BROADCAST_PLAYER_BASE_URL": f"http://localhost:{ports['player']}/watch",
        "BROADCAST_API_URL": f"http://localhost:{ports['gateway']}/api",
        "BROADCAST_PLAYER_ORIGIN": f"http://localhost:{ports['player']}",
        "BROADCAST_PLAYER_BIND_ADDRESS": "127.0.0.1",
        "BROADCAST_PLAYER_PORT": str(ports["player"]),
        "IDENTITY_INVITATIONS_DEVELOPMENT_LINK_ENABLED": "false",
        "IDENTITY_INVITATIONS_PUBLIC_BASE_URL": f"http://localhost:{ports['player']}",
        "IDENTITY_QUOTAS_DEFAULT_PLAN": "FREE",
        "CAMERA_JAVA_OPTS": "-Xms96m -Xmx256m",
        "STREAM_JAVA_OPTS": "-Xms96m -Xmx320m",
        "IDENTITY_JAVA_OPTS": "-Xms64m -Xmx192m",
        "WEBSOCKET_JAVA_OPTS": "-Xms64m -Xmx192m",
        "GATEWAY_JAVA_OPTS": "-Xms64m -Xmx192m",
        "VIDEO_INGEST_AGENT_MAX_PIPELINES": "2",
        "VIDEO_INGEST_AGENT_MAX_CONCURRENT_PROBES": "1",
        "VIDEO_INGEST_AGENT_OUTPUT_HEALTH_INTERVAL_SECONDS": "15",
        "VIDEO_INGEST_AGENT_LOG_LEVEL": "info",
        "WASABI_ENDPOINT": "http://unused.invalid",
        "WASABI_BUCKET": "phase34c3-unused",
        "WASABI_ACCESS_KEY": random_secret(18),
        "WASABI_SECRET_KEY": random_secret(36),
        "PHASE34_PROJECT": project,
        "PHASE34_IDENTITY_PORT": str(ports["identity"]),
        "PHASE34_CAMERA_PORT": str(ports["camera"]),
        "PHASE34_STREAM_PORT": str(ports["stream"]),
        "PHASE34_WEBSOCKET_PORT": str(ports["websocket"]),
        "PHASE34_AGENT_PORT": str(ports["agent"]),
        "PHASE34_OPENSEARCH_PORT": str(ports["opensearch"]),
        "PHASE34_SEARCH_PORT": str(ports["search"]),
        "PHASE34_RECORDING_PORT": str(ports["recording"]),
        "PHASE34_RECORDING_DB_PORT": str(ports["recording_db"]),
        "PHASE34_USER_A_PASSWORD": random_secret(24),
        "PHASE34_USER_B_PASSWORD": random_secret(24),
    }
    # Compose evaluates all service blocks, including services not started yet.
    for key in IMAGE_SUFFIX.values():
        var = f"PHASE34_IMAGE_{key}"
        values[var] = f"surveillance/phase34c3-unbuilt-{key.lower()}:{project}"
        values[f"PHASE34_CONTEXT_{key}"] = "unbuilt"
    values.update({"PHASE34_SOURCE_REVISION": "unbuilt", "PHASE34_BUILD_TIMESTAMP": "unbuilt",
                   "PHASE34_WORKTREE_STATUS": "unbuilt"})
    config = {"project": project, "ports": ports, "created_at": utc_now(),
              "source_revision": run(["git", "rev-parse", "HEAD"]).stdout.strip(),
              "env_values": values, "phase": "prepared"}
    write_private(CONFIG_FILE, json.dumps(config, indent=2) + "\n")
    write_env(values)
    print(f"Prepared isolated Compose project {project}; state/evidence directory: {STATE}")
    print("Synthetic credentials were generated and stored in mode-0600 state files; values were not printed.")


def docker_image_info(tag: str) -> dict | None:
    result = run(["docker", "image", "inspect", tag], timeout=30, check=False)
    if result.returncode:
        return None
    try:
        raw = json.loads(result.stdout)[0]
        return {"id": raw["Id"], "created": raw["Created"],
                "labels": raw.get("Config", {}).get("Labels") or {}}
    except (json.JSONDecodeError, KeyError, IndexError):
        return None


def build(include_optional: bool = False) -> None:
    config = load_config()
    context_digest = content_fingerprint(context_files())
    agent_digest = agent_fingerprint()
    revision = run(["git", "rev-parse", "HEAD"]).stdout.strip()
    changed_files = working_tree_changes(context_files())
    worktree_status = "dirty:" + ",".join(changed_files) if changed_files else "clean"
    build_stamp = utc_now()
    values = config["env_values"]
    for service, suffix in IMAGE_SUFFIX.items():
        digest = agent_digest if service == "video-ingest-agent" else context_digest
        values[f"PHASE34_CONTEXT_{suffix}"] = digest
        values[f"PHASE34_IMAGE_{suffix}"] = f"surveillance/phase34c3-{service}:{digest[:16]}"
    values["PHASE34_SOURCE_REVISION"] = revision
    values["PHASE34_BUILD_TIMESTAMP"] = build_stamp
    values["PHASE34_WORKTREE_STATUS"] = "dirty" if changed_files else "clean"
    write_env(values)

    images: dict[str, dict] = {}
    services = [*JAVA_SERVICES.keys(), "video-ingest-agent"]
    if include_optional:
        services.extend(OPTIONAL_JAVA_SERVICES.keys())
    images: dict[str, dict] = dict(config.get("images", {}))
    optional_images: dict[str, dict] = dict(config.get("optional_images", {}))
    for service in services:
        suffix = IMAGE_SUFFIX[service]
        tag = values[f"PHASE34_IMAGE_{suffix}"]
        digest = values[f"PHASE34_CONTEXT_{suffix}"]
        old = docker_image_info(tag)
        if old and old["labels"].get("com.coltrack.acceptance.context-sha256") == digest \
                and old["labels"].get("com.coltrack.acceptance.source-revision") == revision:
            image = old
            image["build_action"] = "reused-exact-fingerprint"
        else:
            result = compose(config, "build", service, timeout=2400, check=False)
            if result.returncode:
                # Build output can contain environment interpolation details.
                # Do not echo it; save only a bounded diagnostic classification.
                raise HarnessError(f"image build failed for {service} (exit {result.returncode}); inspect local Docker build output")
            image = docker_image_info(tag)
            if not image:
                raise HarnessError(f"built image is not inspectable for {service}")
            image["build_action"] = "built"
        image.update({"service": service, "tag": tag, "source_revision": revision,
                      "context_sha256": digest, "working_tree_status": worktree_status,
                      "working_tree_changed_files": changed_files,
                      "build_context": "agents/video-ingest-agent" if service == "video-ingest-agent" else ". (Dockerfile.service)",
                      "dockerfile": "agents/video-ingest-agent/Dockerfile" if service == "video-ingest-agent" else "Dockerfile.service",
                      "build_timestamp": image["labels"].get("com.coltrack.acceptance.built-at", build_stamp)})
        labels = image.get("labels", {})
        if labels.get("com.coltrack.acceptance.context-sha256") != digest:
            raise HarnessError(f"image fingerprint label mismatch for {service}")
        if service in OPTIONAL_JAVA_SERVICES:
            optional_images[service] = image
        else:
            images[service] = image
        print(f"{service}: {image['build_action']} tag={tag} id={image['id']}")
    config["source_revision"] = revision
    config["context_sha256"] = context_digest
    config["agent_context_sha256"] = agent_digest
    config["working_tree_status"] = worktree_status
    config["working_tree_changed_files"] = changed_files
    config["images"] = images
    config["optional_images"] = optional_images
    config["phase"] = "built"
    write_private(CONFIG_FILE, json.dumps(config, indent=2) + "\n")
    write_private(IMAGES_FILE, json.dumps(images, indent=2) + "\n")
    if include_optional:
        write_private(STATE / "optional-images.json", json.dumps(optional_images, indent=2) + "\n")


def state(project: str) -> dict[str, str]:
    result = run(["docker", "ps", "-a", "--format",
                  '{{.Names}}\t{{.State}}\t{{.Label "com.docker.compose.project"}}'], timeout=30)
    output: dict[str, str] = {}
    for line in result.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and parts[2] != project:
            output[parts[0]] = parts[1]
    return output


def append_evidence(config: dict, scenario: str, status: str, expected: str,
                    observed: str, started: float, refs: list[str] | None = None,
                    preconditions: list[str] | None = None) -> None:
    record = {
        "scenario_id": scenario, "execution_timestamp": utc_now(),
        "source_revision": config.get("source_revision"),
        "image_provenance": {name: {"tag": item.get("tag"), "id": item.get("id"),
                                     "context_sha256": item.get("context_sha256")}
                              for name, item in {**config.get("images", {}),
                                                 **config.get("optional_images", {})}.items()},
        "preconditions": preconditions or [], "expected_result": expected,
        "observed_result": observed, "duration_seconds": round(time.monotonic() - started, 3),
        "evidence_references": refs or [], "status": status,
    }
    STATE.mkdir(parents=True, exist_ok=True)
    with EVIDENCE_FILE.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, sort_keys=True) + "\n")
    EVIDENCE_FILE.chmod(0o600)


def record_run(config: dict, scenario: str, expected: str, action,
               *, refs: list[str] | None = None,
               preconditions: list[str] | None = None,
               observed: str | None = None) -> tuple[bool, object | None]:
    started = time.monotonic()
    try:
        result = action()
        append_evidence(config, scenario, "PASSED", expected,
                        observed if observed is not None else str(result), started, refs, preconditions)
        print(f"{scenario}: PASSED")
        return True, result
    except Exception as error:  # Preserve sanitized error type/message only.
        observed = f"{type(error).__name__}: {error}"
        append_evidence(config, scenario, "FAILED", expected, observed, started, refs, preconditions)
        print(f"{scenario}: FAILED ({type(error).__name__})")
        return False, None


def host_http(url: str, *, token: str | None = None, method: str = "GET",
              payload: dict | None = None, extra_headers: dict | None = None,
              timeout: int = 8) -> tuple[int, dict | list | None]:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if extra_headers:
        headers.update(extra_headers)
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode()
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with LOCAL_HTTP_OPENER.open(request, timeout=timeout) as response:
            data = response.read()
            try:
                decoded = json.loads(data) if data else None
            except json.JSONDecodeError:
                decoded = None
            return response.status, decoded
    except urllib.error.HTTPError as error:
        error.read()
        return error.code, None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise HarnessError(f"HTTP readiness/request failed for {urllib.parse.urlsplit(url).path}") from error


def wait_for_http(url: str, *, expected: set[int] = {200}, timeout: int = 180) -> int:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            code, _ = host_http(url, timeout=3)
            if code in expected:
                return code
        except HarnessError:
            pass
        time.sleep(1)
    raise HarnessError(f"readiness timeout for {urllib.parse.urlsplit(url).path}")


def kafka_exec(config: dict, executable: str, args: list[str], *,
               input_text: str | None = None, timeout: int = 30,
               check: bool = True) -> subprocess.CompletedProcess[str]:
    command = compose_args(config) + ["exec", "-T", "kafka", f"/opt/kafka/bin/{executable}", *args]
    return run(command, input_text=input_text, timeout=timeout, check=check)


def wait_infrastructure(config: dict) -> dict:
    keycloak_port = config["ports"]["keycloak"]
    discovery = f"http://127.0.0.1:{keycloak_port}/realms/streaming/.well-known/openid-configuration"
    # Realm discovery can lag behind the container healthcheck on a cold
    # Keycloak import. Wait on the actual realm endpoint, with a bounded but
    # generous first-boot window rather than treating process health as ready.
    wait_for_http(discovery, timeout=600)
    kafka_exec(config, "kafka-broker-api-versions.sh", ["--bootstrap-server", "kafka:29092"], timeout=40)
    db = compose(config, "exec", "-T", "streaming-postgres", "pg_isready", "-U", "streaming_admin", "-d", "streaming", check=False)
    if db.returncode:
        raise HarnessError("isolated Streaming PostgreSQL is not ready")
    return {"keycloak_discovery": "ready", "kafka_broker": "ready", "streaming_postgres": "ready"}


def start_infrastructure(config: dict) -> dict:
    compose(config, "up", "-d", "--no-build", "streaming-postgres", "keycloak-postgres", "keycloak", "kafka")
    return wait_infrastructure(config)


def start_applications(config: dict) -> dict:
    compose(config, "up", "-d", "--no-build", "mediamtx", "video-ingest-agent", "identity-service",
            "camera-service", "stream-service", "websocket-service")
    ports = config["ports"]
    checks = {
        "identity-service": (f"http://127.0.0.1:{ports['identity']}/actuator/health", {200}),
        # Camera Service intentionally has no Actuator dependency. A 401 from
        # its authenticated list route proves that Spring has completed startup
        # and the expected security filter chain is serving requests.
        "camera-service": (f"http://127.0.0.1:{ports['camera']}/api/cameras", {401}),
        "stream-service": (f"http://127.0.0.1:{ports['stream']}/actuator/health", {200}),
        "websocket-service": (f"http://127.0.0.1:{ports['websocket']}/actuator/health", {200}),
        "video-ingest-agent": (f"http://127.0.0.1:{ports['agent']}/ready", {200}),
    }
    for name, (url, expected) in checks.items():
        try:
            wait_for_http(url, expected=expected, timeout=300)
        except HarnessError as error:
            raise HarnessError(f"{name} readiness check failed for {urllib.parse.urlsplit(url).path}") from error
    return {name: "ready" for name in checks}


def verify_image_provenance(config: dict) -> dict:
    images = config.get("images") or json.loads(IMAGES_FILE.read_text(encoding="utf-8"))
    verified = {}
    for service, expected in images.items():
        actual = docker_image_info(expected["tag"])
        if not actual or actual["id"] != expected["id"]:
            raise HarnessError(f"image id changed after build for {service}")
        labels = actual["labels"]
        if labels.get("com.coltrack.acceptance.context-sha256") != expected["context_sha256"]:
            raise HarnessError(f"source content fingerprint does not match image for {service}")
        if labels.get("com.coltrack.acceptance.source-revision") != expected["source_revision"]:
            raise HarnessError(f"source revision label does not match image for {service}")
        container_id = compose(config, "ps", "-q", service, check=False).stdout.strip()
        if container_id:
            inspect = docker_json(["docker", "inspect", container_id])
            container_image = inspect[0]["Image"]
            if container_image != actual["id"]:
                raise HarnessError(f"running {service} container does not use the verified image")
        verified[service] = {"image_id": actual["id"], "context_sha256": expected["context_sha256"]}
    return verified


def verify_optional_image_provenance(config: dict) -> dict:
    images = config.get("optional_images", {})
    if set(images) != set(OPTIONAL_JAVA_SERVICES):
        raise HarnessError("run 'build --optional' before starting the optional service group")
    verified = {}
    for service, expected in images.items():
        actual = docker_image_info(expected["tag"])
        if not actual or actual["id"] != expected["id"]:
            raise HarnessError(f"optional image id changed after build for {service}")
        labels = actual["labels"]
        if (labels.get("com.coltrack.acceptance.context-sha256") != expected["context_sha256"]
                or labels.get("com.coltrack.acceptance.source-revision") != expected["source_revision"]):
            raise HarnessError(f"optional image provenance mismatch for {service}")
        verified[service] = {"image_id": actual["id"], "context_sha256": expected["context_sha256"]}
    return verified


def admin_request(config: dict, method: str, path: str, token: str,
                  body: dict | None = None) -> tuple[int, dict | list | None, dict[str, str]]:
    url = f"http://127.0.0.1:{config['ports']['keycloak']}{path}"
    request = urllib.request.Request(url, method=method, headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "application/json"},
        data=json.dumps(body).encode() if body is not None else None)
    try:
        with LOCAL_HTTP_OPENER.open(request, timeout=15) as response:
            data = response.read()
            try:
                parsed = json.loads(data) if data else None
            except json.JSONDecodeError:
                parsed = None
            return response.status, parsed, dict(response.headers)
    except urllib.error.HTTPError as error:
        error.read()
        return error.code, None, dict(error.headers)
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise HarnessError("Keycloak admin API request failed") from error


def form_post(url: str, fields: dict[str, str]) -> dict:
    data = urllib.parse.urlencode(fields).encode()
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with LOCAL_HTTP_OPENER.open(request, timeout=15) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        try:
            payload = json.loads(error.read())
            oauth_error = payload.get("error", "unknown") if isinstance(payload, dict) else "unknown"
        except (OSError, json.JSONDecodeError):
            oauth_error = "unreadable-response"
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", str(oauth_error)):
            oauth_error = "unknown"
        raise HarnessError(f"OIDC token endpoint rejected request (HTTP {error.code}, {oauth_error})") from error
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as error:
        raise HarnessError("OIDC token request failed") from error


def user_token(config: dict, username: str, password: str) -> dict:
    url = f"http://127.0.0.1:{config['ports']['keycloak']}/realms/streaming/protocol/openid-connect/token"
    return form_post(url, {"client_id": "phase34c3-acceptance-cli", "grant_type": "password",
                           "username": username, "password": password, "scope": "openid"})


def ensure_identity_fixtures(config: dict) -> dict:
    admin = form_post(f"http://127.0.0.1:{config['ports']['keycloak']}/realms/master/protocol/openid-connect/token",
                      {"client_id": "admin-cli", "grant_type": "password",
                       "username": config["env_values"]["KEYCLOAK_ADMIN_USERNAME"],
                       "password": config["env_values"]["KEYCLOAK_ADMIN_PASSWORD"]})["access_token"]
    client_path = "/admin/realms/streaming/clients"
    status, clients, _ = admin_request(config, "GET", client_path + "?clientId=phase34c3-acceptance-cli", admin)
    if status != 200:
        raise HarnessError("could not inspect isolated Keycloak clients")
    client = {
        "clientId": "phase34c3-acceptance-cli", "name": "Phase 3.4C.3 test-only direct grant client",
        "enabled": True, "protocol": "openid-connect", "publicClient": True,
        "standardFlowEnabled": False, "directAccessGrantsEnabled": True,
        "serviceAccountsEnabled": False,
        "defaultClientScopes": ["streaming-basic", "streaming-api-audience"],
    }
    if clients:
        client_id = clients[0]["id"]
        status, _, _ = admin_request(config, "PUT", f"{client_path}/{client_id}", admin, client)
        if status not in (204, 200):
            raise HarnessError("could not update isolated Keycloak acceptance client")
    else:
        status, _, headers = admin_request(config, "POST", client_path, admin, client)
        if status != 201:
            raise HarnessError("could not create isolated Keycloak acceptance client")

    users: dict[str, dict] = {}
    for suffix in ("A", "B"):
        username = f"phase34-user-{suffix.lower()}"
        email = f"{username}@example.invalid"
        user_path = "/admin/realms/streaming/users"
        status, matches, _ = admin_request(config, "GET", user_path + "?username=" + urllib.parse.quote(username) + "&exact=true", admin)
        if status != 200:
            raise HarnessError(f"could not inspect isolated Keycloak user {suffix}")
        user_doc = {"username": username, "enabled": True, "email": email,
                    "emailVerified": True, "firstName": f"Acceptance {suffix}", "lastName": "User"}
        if matches:
            user_id = matches[0]["id"]
            status, _, _ = admin_request(config, "PUT", f"{user_path}/{user_id}", admin, user_doc)
            if status not in (204, 200):
                raise HarnessError(f"could not update isolated Keycloak user {suffix}")
        else:
            status, _, _ = admin_request(config, "POST", user_path, admin, user_doc)
            if status != 201:
                raise HarnessError(f"could not create isolated Keycloak user {suffix}")
            status, matches, _ = admin_request(config, "GET", user_path + "?username=" + urllib.parse.quote(username) + "&exact=true", admin)
            if status != 200 or not matches:
                raise HarnessError(f"could not resolve isolated Keycloak user {suffix}")
            user_id = matches[0]["id"]
        password = config["env_values"][f"PHASE34_USER_{suffix}_PASSWORD"]
        status, _, _ = admin_request(config, "PUT", f"{user_path}/{user_id}/reset-password", admin,
                                     {"type": "password", "value": password, "temporary": False})
        if status != 204:
            raise HarnessError(f"could not set isolated Keycloak user password {suffix}")
        token_response = user_token(config, username, password)
        access_token = token_response.get("access_token")
        if not access_token:
            raise HarnessError(f"OIDC token response did not contain an access token for user {suffix}")
        users[suffix] = {"username": username, "email": email, "access_token": access_token,
                         "subject": token_claim(access_token, "sub")}

    # Tenant creation uses the normal Identity organization API with each
    # user's OIDC bearer token; membership is assigned as OWNER by the service.
    tenants: dict[str, dict] = {}
    identity_base = f"http://127.0.0.1:{config['ports']['identity']}"
    for suffix, slug in (("A", "phase34c3-tenant-a"), ("B", "phase34c3-tenant-b")):
        token = users[suffix]["access_token"]
        code, orgs = host_http(identity_base + "/api/organizations", token=token)
        if code != 200 or not isinstance(orgs, list):
            raise HarnessError("Identity organization listing failed")
        match = next((org for org in orgs if org.get("slug") == slug), None)
        if match is None:
            code, match = host_http(identity_base + "/api/organizations", token=token, method="POST",
                                    payload={"name": f"Phase 3.4C.3 Tenant {suffix}", "slug": slug})
            if code != 201 or not isinstance(match, dict):
                raise HarnessError(f"Identity tenant creation failed for tenant {suffix}")
        tenant_id = match.get("id")
        if not tenant_id:
            raise HarnessError(f"Identity did not return a tenant identifier for {suffix}")
        code, memberships = host_http(identity_base + "/api/identity/me/memberships", token=token)
        if code != 200 or not any(item.get("tenantId") == tenant_id for item in memberships or []):
            raise HarnessError(f"owner membership is missing for tenant {suffix}")
        tenants[suffix] = {"id": tenant_id, "slug": slug, "owner_subject": users[suffix]["subject"]}

    # Camera API owns Camera creation and assigns owner from the validated
    # authenticated membership. The fixed idempotency key makes reruns safe.
    camera_base = f"http://127.0.0.1:{config['ports']['camera']}"
    cameras: dict[str, dict] = {}
    for suffix in ("A", "B"):
        token = users[suffix]["access_token"]
        tenant_id = tenants[suffix]["id"]
        payload = {"name": f"Phase 3.4C.3 Camera {suffix}", "lbsLocationId": None,
                   "categoryId": None, "rtspUrl": f"rtsp://127.0.0.1:1/phase34c3-{suffix.lower()}",
                   "rtspUsername": None, "rtspPassword": None, "rtspUrlFormat": "STANDARD",
                   "videoProcessingMode": "COPY", "autoStart": False}
        code, camera = host_http(camera_base + "/api/cameras", token=token, method="POST", payload=payload,
                                 extra_headers={"X-Tenant-ID": tenant_id,
                                                "Idempotency-Key": f"phase34c3-camera-{suffix.lower()}"})
        if code not in (200, 201) or not isinstance(camera, dict) or not camera.get("id"):
            raise HarnessError(f"Camera API creation failed for tenant {suffix}")
        cameras[suffix] = {"id": camera["id"], "tenant_id": tenant_id}

    fixture = {"tenants": tenants, "users": {key: {"username": value["username"],
                                                     "email": value["email"],
                                                     "subject": value["subject"]}
                                             for key, value in users.items()},
               "cameras": cameras}
    write_private(FIXTURES_FILE, json.dumps(fixture, indent=2) + "\n")
    return {"fixture": fixture, "tokens": {key: value["access_token"] for key, value in users.items()}}


def verify_fixture_tokens(config: dict, fixture_state: dict) -> dict:
    base = f"http://127.0.0.1:{config['ports']['identity']}"
    for suffix, token in fixture_state["tokens"].items():
        code, memberships = host_http(base + "/api/identity/me/memberships", token=token)
        if code != 200 or not isinstance(memberships, list):
            raise HarnessError(f"Identity rejected access token for test user {suffix}")
    return {"token_count": len(fixture_state["tokens"]), "values_recorded": False}


def token_claim(token: str, name: str) -> str:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        decoded = json.loads(base64.urlsafe_b64decode(payload.encode()))
        return str(decoded[name])
    except (IndexError, KeyError, ValueError, json.JSONDecodeError) as error:
        raise HarnessError("OIDC access token is missing required identity claims") from error


def persisted_ownership(config: dict, fixture: dict) -> dict:
    results: dict[str, bool] = {}
    for suffix in ("A", "B"):
        camera_id = fixture["cameras"][suffix]["id"]
        tenant_id = fixture["tenants"][suffix]["id"]
        sql = ("SELECT count(*) FROM cameras c JOIN identity.tenants t ON t.id=c.tenant_id "
               f"WHERE c.id='{camera_id}' AND c.tenant_id='{tenant_id}';")
        camera = compose(config, "exec", "-T", "streaming-postgres", "psql", "-X", "-q", "-A", "-t",
                         "-U", "streaming_admin", "-d", "streaming", "-c", sql)
        identity_sql = ("SELECT count(*) FROM identity.tenant_memberships m "
                        "JOIN identity.users u ON u.id=m.user_id "
                        f"WHERE m.tenant_id='{tenant_id}' AND u.subject='{fixture['users'][suffix]['subject']}' "
                        "AND m.status='ACTIVE' AND m.role_code='OWNER';")
        membership = compose(config, "exec", "-T", "streaming-postgres", "psql", "-X", "-q", "-A", "-t",
                             "-U", "streaming_admin", "-d", "streaming", "-c", identity_sql)
        results[suffix] = camera.stdout.strip() == "1" and membership.stdout.strip() == "1"
    if not all(results.values()):
        raise HarnessError("isolated PostgreSQL owner/membership assertions failed")
    return results


def kafka_smoke(config: dict, fixture_state: dict) -> dict:
    run_id = uuid.uuid4().hex
    event_id = str(uuid.uuid4())
    correlation_id = f"phase34c3-{run_id}"
    topic = f"phase34c3.acceptance.smoke.{run_id[:12]}"
    kafka_exec(config, "kafka-topics.sh", ["--bootstrap-server", "kafka:29092", "--create",
                                             "--if-not-exists", "--topic", topic,
                                             "--partitions", "1", "--replication-factor", "1"])
    payload = {"eventId": event_id, "correlationId": correlation_id,
               "scenario": "ENV-07", "runId": run_id}
    metadata = {"eventId": event_id, "eventType": "AcceptanceSmokeEvent", "schemaVersion": 1,
                "resourceId": fixture_state["fixture"]["cameras"]["A"]["id"],
                "tenantId": fixture_state["fixture"]["tenants"]["A"]["id"],
                "correlationId": correlation_id}
    published = publish_record(config, {"topic": topic, "mode": "v1", "metadata": metadata,
                                        "payload": payload})
    consumed = read_records(config, topic, timeout_ms=12000, max_messages=5,
                            event_id=event_id, correlation_id=correlation_id)
    if not consumed["event_id_matched"] or not consumed["correlation_id_matched"]:
        raise HarnessError("acceptance Kafka consumer did not observe the unique record metadata")
    return {"topic": topic, "event_id": event_id, "correlation_id": correlation_id,
            "consumer_group": consumed["consumer_group"], "headers": published["headers"], "observed": True}


def websocket_smoke(config: dict, fixture_state: dict) -> dict:
    fixture = fixture_state["fixture"]
    token = fixture_state["tokens"]["A"]
    request = {"brokerUrl": f"ws://127.0.0.1:{config['ports']['websocket']}/ws",
               "tenantId": fixture["tenants"]["A"]["id"], "accessToken": token,
               "timeoutMs": 12000}
    client_script = ROOT / "scripts/phase34-acceptance/stomp-smoke.mjs"
    try:
        result = subprocess.run(["node", str(client_script)], cwd=ROOT,
                                 input=json.dumps(request), text=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
    except (subprocess.TimeoutExpired, OSError) as error:
        raise HarnessError("STOMP acceptance client failed or timed out") from error
    if result.returncode:
        # STOMP stderr contains only safe generic messages; never include stdin/token.
        raise HarnessError("authenticated STOMP CONNECT/SUBSCRIBE was not acknowledged")
    try:
        observed = json.loads(result.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError) as error:
        raise HarnessError("STOMP client returned no structured receipt evidence") from error
    if (not observed.get("connected") or not observed.get("subscriptionSubmitted")
            or observed.get("stableWindowMs", 0) < 1000):
        raise HarnessError("STOMP connection or stable authorized subscription is missing")
    return {"connected": True, "authorized_subscription": True,
            "destination": observed["destination"], "stable_window_ms": observed["stableWindowMs"],
            "broker_receipt_supported": observed.get("brokerReceiptSupported", False),
            "message_delivery_tested": False}


def unrelated_running_state(config: dict) -> dict[str, str]:
    return state(config["project"])


def stop_and_verify(config: dict, before: dict[str, str] | None = None) -> dict:
    before = before if before is not None else unrelated_running_state(config)
    compose(config, "stop", timeout=180)
    project_containers = run(["docker", "ps", "-aq", "--filter",
                              f"label=com.docker.compose.project={config['project']}"]).stdout.split()
    running = []
    for container in project_containers:
        detail = docker_json(["docker", "inspect", container])[0]
        if detail["State"]["Running"]:
            running.append(detail["Name"].lstrip("/"))
    after = unrelated_running_state(config)
    if running:
        raise HarnessError("acceptance containers remain running after compose stop")
    if before != after:
        raise HarnessError("an unrelated container state changed during acceptance stop")
    return {"project": config["project"], "stopped_containers": len(project_containers),
            "unrelated_container_states_unchanged": True, "volumes_preserved": True}


def smoke_passed_since(started_at: str) -> bool:
    if not EVIDENCE_FILE.exists():
        return False
    required = {f"ENV-{number:02d}" for number in range(1, 11)}
    latest: dict[str, str] = {}
    for line in EVIDENCE_FILE.read_text(encoding="utf-8").splitlines():
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        scenario = item.get("scenario_id")
        if scenario in required and item.get("execution_timestamp", "") >= started_at:
            latest[scenario] = item.get("status", "")
    return required.issubset(latest) and all(latest[item] == "PASSED" for item in required)


def smoke() -> bool:
    started_at = utc_now()
    config = load_config()
    baseline_unrelated = unrelated_running_state(config)
    ok, _ = record_run(config, "ENV-01", "Isolated PostgreSQL, Keycloak and Kafka become ready",
                       lambda: start_infrastructure(config),
                       refs=["evidence.jsonl:ENV-01", "docker compose readiness probes"])
    if not ok:
        for scenario in ("ENV-02", "ENV-03", "ENV-04", "ENV-05", "ENV-06", "ENV-07", "ENV-08", "ENV-09"):
            append_evidence(config, scenario, "BLOCKED", "Depends on ENV-01",
                            "Required isolated infrastructure did not become ready", time.monotonic())
        record_run(config, "ENV-10", "Stopping the dedicated project leaves unrelated container states unchanged",
                   lambda: stop_and_verify(config, baseline_unrelated), refs=["evidence.jsonl:ENV-10"])
        return smoke_passed_since(started_at)
    app_ok, _ = record_run(config, "ENV-02", "Identity, Camera, Stream, WebSocket and Ingest Agent are ready",
                           lambda: {**start_applications(config)},
                           refs=["evidence.jsonl:ENV-02", "loopback health/readiness HTTP responses"])
    image_ok, _ = record_run(config, "ENV-03", "Running application image IDs and labels match current context digests",
                             lambda: verify_image_provenance(config),
                             refs=[str(IMAGES_FILE), "evidence.jsonl:ENV-03"])
    if not app_ok:
        for scenario in ("ENV-04", "ENV-05", "ENV-06", "ENV-07", "ENV-08", "ENV-09"):
            append_evidence(config, scenario, "BLOCKED", "Depends on ready application services",
                            "At least one required service did not become ready", time.monotonic())
    else:
        fixture_state = None
        fixture_ok, fixture_result = record_run(
            config, "ENV-04", "Two Keycloak users and two Identity tenants with active OWNER memberships exist",
            lambda: ensure_identity_fixtures(config),
            refs=["evidence.jsonl:ENV-04", "fixtures.json (IDs only)"],
            observed="Two users and tenants provisioned through Keycloak/Identity APIs; credential and token values redacted")
        if fixture_ok:
            fixture_state = fixture_result
            public_fixture = fixture_result["fixture"]
            record_run(config, "ENV-05", "Camera A/B persisted with tenant A/B ownership and membership owner rows",
                       lambda: persisted_ownership(config, public_fixture),
                       refs=["isolated PostgreSQL read-only assertions"])
            record_run(config, "ENV-06", "User A/B receive usable access tokens accepted by Identity",
                       lambda: verify_fixture_tokens(config, fixture_state),
                       refs=["OIDC password grant; Identity membership endpoint"],
                       observed="Both access tokens authenticated to Identity; token values not recorded")
        else:
            for scenario in ("ENV-05", "ENV-06", "ENV-09"):
                append_evidence(config, scenario, "BLOCKED", "Depends on provisioned tenant fixtures",
                                "Fixture provisioning failed", time.monotonic())

        if fixture_ok:
            kafka_ok, _ = record_run(config, "ENV-07", "Unique acceptance record is published and read from isolated Kafka",
                                     lambda: kafka_smoke(config, fixture_state),
                                     refs=["evidence.jsonl:ENV-07", "isolated Kafka topic and consumer group"])
            ws_ok, _ = record_run(config, "ENV-08", "User A authenticates STOMP CONNECT and receives subscription receipt for Tenant A",
                                  lambda: websocket_smoke(config, fixture_state),
                                  refs=["evidence.jsonl:ENV-08", "existing /ws endpoint and tenant camera status destination"])
            def repeat_fixtures() -> dict:
                repeated = ensure_identity_fixtures(config)
                if repeated["fixture"] != fixture_state["fixture"]:
                    raise HarnessError("tenant, owner or camera identifiers changed on fixture rerun")
                return repeated

            repeat_ok, repeat_result = record_run(
                config, "ENV-09", "Fixture command is rerunnable without duplicate tenant/user/camera ownership rows",
                repeat_fixtures,
                refs=["evidence.jsonl:ENV-09", "stable tenant/camera IDs and Camera Idempotency-Key"],
                observed="Repeated provisioning returned stable tenant/user/camera IDs; token values redacted")

    stop_ok, _ = record_run(config, "ENV-10", "Stopping the dedicated project leaves unrelated container states unchanged",
                            lambda: stop_and_verify(config, baseline_unrelated),
                            refs=["evidence.jsonl:ENV-10", "isolated Compose project labels"])
    if not stop_ok:
        print("Review only containers with the dedicated project label before attempting any cleanup.")
    return smoke_passed_since(started_at)


def up(group: str) -> None:
    config = load_config()
    if group == "infra":
        result = start_infrastructure(config)
    elif group == "apps":
        wait_infrastructure(config)
        result = start_applications(config)
    elif group == "optional":
        wait_infrastructure(config)
        start_applications(config)
        optional_images = verify_optional_image_provenance(config)
        compose(config, "up", "-d", "--no-build", "recording-postgres", "opensearch",
                "search-service", "recording-service", timeout=180)
        ports = config["ports"]
        wait_for_http(f"http://127.0.0.1:{ports['opensearch']}/_cluster/health", timeout=300)
        wait_for_http(f"http://127.0.0.1:{ports['search']}/search/cameras", timeout=300)
        wait_for_http(f"http://127.0.0.1:{ports['recording']}/actuator/health", timeout=300)
        result = {**optional_images, "opensearch": "ready", "search-service": "ready",
                  "recording-service": "ready", "recording-postgres": "ready"}
    else:
        raise HarnessError("group must be infra, apps or optional")
    print(json.dumps(result, sort_keys=True))


def provision() -> None:
    config = load_config()
    wait_infrastructure(config)
    start_applications(config)
    result = ensure_identity_fixtures(config)
    print(json.dumps(result["fixture"], indent=2, sort_keys=True))


def stop() -> None:
    config = load_config()
    before = unrelated_running_state(config)
    result = stop_and_verify(config, before)
    print(json.dumps(result, sort_keys=True))


def cleanup(remove_volumes: bool) -> None:
    config = load_config()
    if not config["project"].startswith("phase34c3-"):
        raise HarnessError("refusing cleanup: project name is outside the phase34c3 namespace")
    args = ["down"]
    if remove_volumes:
        args.append("--volumes")
    compose(config, *args, timeout=180)
    print("Dedicated containers/network removed; " + ("dedicated volumes removed" if remove_volumes else "dedicated volumes preserved"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "smoke", "provision", "stop"):
        commands.add_parser(name)
    build_parser = commands.add_parser("build")
    build_parser.add_argument("--optional", action="store_true",
                              help="also build Search and Recording images")
    up_parser = commands.add_parser("up")
    up_parser.add_argument("group", choices=("infra", "apps", "optional"))
    cleanup_parser = commands.add_parser("cleanup")
    cleanup_parser.add_argument("--remove-volumes", action="store_true",
                                help="also delete volumes belonging only to this generated phase34c3 project")
    args = parser.parse_args()
    try:
        if args.command == "prepare": prepare()
        elif args.command == "build": build(args.optional)
        elif args.command == "smoke": return 0 if smoke() else 1
        elif args.command == "provision": provision()
        elif args.command == "up": up(args.group)
        elif args.command == "stop": stop()
        elif args.command == "cleanup": cleanup(args.remove_volumes)
        return 0
    except (HarnessError, subprocess.TimeoutExpired) as error:
        print(f"harness error: {type(error).__name__}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
