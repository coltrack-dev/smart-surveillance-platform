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
MEDIA_OVERRIDE = ROOT / "scripts/phase34-acceptance/compose.media.override.yml"
E4_OVERRIDE = ROOT / "scripts/phase34-acceptance/phase34e4-rollout.override.yml"
ROTATION_OVERRIDE = Path(os.environ.get("PHASE34_ACCEPTANCE_ROTATION_OVERRIDE", ""))
E4_REUSED_IMAGE_TAGS = {
    "IDENTITY": "surveillance/phase34c3-identity-service:00a8c7011829907e",
    "CAMERA": "surveillance/phase34c3-camera-service:7e31d3b70e82368f",
    "STREAM": "surveillance/phase34e4-stream-service:e4-rollout-20261130",
    "AGENT": "surveillance/phase34e3-video-ingest-agent:source-20261129",
}
NETWORK_OVERRIDE = Path(os.environ.get("PHASE34_ACCEPTANCE_NETWORK_OVERRIDE", ""))
AGENT_DOCKERFILE = ROOT / "agents/video-ingest-agent/Dockerfile"
AGENT_ROOT = ROOT / "agents/video-ingest-agent"
STATE = Path(os.environ.get("PHASE34_ACCEPTANCE_STATE_DIR", "/tmp/phase34c3-acceptance"))
PROJECT_PREFIX = os.environ.get("PHASE34_ACCEPTANCE_PROJECT_PREFIX", "phase34c3").strip()
CONFIG_FILE = STATE / "harness-state.json"
ENV_FILE = STATE / "compose.env"
FIXTURES_FILE = STATE / "fixtures.json"
EVIDENCE_DIR = Path(os.environ.get("PHASE34_ACCEPTANCE_EVIDENCE_DIR", str(STATE)))
EVIDENCE_FILE = EVIDENCE_DIR / "evidence.jsonl"
IMAGES_FILE = STATE / "images.json"
BASE_IMAGES_FILE = Path(os.environ.get("PHASE34_ACCEPTANCE_IMAGE_MANIFEST",
                                      "/tmp/phase34c3-acceptance/images.json"))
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
    args = ["docker", "compose", "--project-name", config["project"],
            "--env-file", str(ENV_FILE), "-f", str(ROOT / "docker-compose.streaming.yml"),
            "-f", str(OVERRIDE), "-f", str(OPTIONAL_OVERRIDE), "-f", str(MEDIA_OVERRIDE)]
    if NETWORK_OVERRIDE.is_file():
        args.extend(["-f", str(NETWORK_OVERRIDE)])
    if config.get("project", "").startswith(("phase34e4-", "phase34e5-")):
        args.extend(["-f", str(E4_OVERRIDE)])
    if ROTATION_OVERRIDE.is_file():
        args.extend(["-f", str(ROTATION_OVERRIDE)])
    if config.get("project", "").startswith("phase34f2-"):
        args.extend(["-f", str(ROOT / "scripts/phase34-acceptance/compose.f2.override.yml")])
    return args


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
    if not re.fullmatch(r"phase34c[345]|phase34d|phase34e[45]|phase34f2", PROJECT_PREFIX):
        raise HarnessError("unsupported acceptance project prefix")
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    STATE.chmod(0o700)
    if CONFIG_FILE.exists():
        config = load_config()
        if not config.get("project", "").startswith(PROJECT_PREFIX + "-"):
            raise HarnessError("refusing to adopt a state file outside the selected acceptance project namespace")
        project_containers = run(["docker", "ps", "-aq", "--filter",
                                  f"label=com.docker.compose.project={config['project']}"])
        if project_containers.stdout.strip():
            config["existing_project_resources"] = True
        used = set(config.get("ports", {}).values())
        for name in ("opensearch", "search", "recording", "recording_db"):
            if name not in config["ports"]:
                config["ports"][name] = choose_port(used)
        if PROJECT_PREFIX == "phase34f2":
            config["ports"].setdefault("kafka", choose_port(used))
            values = config["env_values"]
            values["PHASE34_KAFKA_PORT"] = str(config["ports"]["kafka"])
            values.update({"PHASE34_APPLICATION_SUBNET": "10.251.0.0/24",
                           "STREAMING_MEDIA_AUTH_SUBNET": "10.251.1.0/29",
                           "STREAMING_MEDIA_AUTH_MEDIAMTX_IP": "10.251.1.2",
                           "STREAMING_MEDIA_AUTH_STREAM_SERVICE_IP": "10.251.1.3"})
            config["env_values"] = values
        values = config["env_values"]
        if PROJECT_PREFIX in {"phase34e4", "phase34e5"}:
            app_subnet = "10.249.0.0/24" if PROJECT_PREFIX == "phase34e5" else "10.248.0.0/24"
            media_subnet = "10.249.1.0/29" if PROJECT_PREFIX == "phase34e5" else "10.248.1.0/29"
            media_mtx_ip = "10.249.1.2" if PROJECT_PREFIX == "phase34e5" else "10.248.1.2"
            stream_media_ip = "10.249.1.3" if PROJECT_PREFIX == "phase34e5" else "10.248.1.3"
            values.update({
                "PHASE34_APPLICATION_SUBNET": app_subnet,
                "STREAMING_MEDIA_AUTH_SUBNET": media_subnet,
                "STREAMING_MEDIA_AUTH_MEDIAMTX_IP": media_mtx_ip,
                "STREAMING_MEDIA_AUTH_STREAM_SERVICE_IP": stream_media_ip,
                "STREAMING_MEDIA_CREDENTIALS_MODE": "internal",
                "STREAMING_MEDIAMTX_AUTH_METHOD": "internal",
            })
            if not values.get("STREAMING_MEDIA_CREDENTIAL_ENCRYPTION_KEY"):
                values["STREAMING_MEDIA_CREDENTIAL_ENCRYPTION_KEY"] = base64.b64encode(
                    secrets.token_bytes(32)).decode()
            for suffix, tag in E4_REUSED_IMAGE_TAGS.items():
                values[f"PHASE34_IMAGE_{suffix}"] = tag
        if ROTATION_OVERRIDE.is_file():
            values["STREAMING_MEDIA_CREDENTIALS_MODE"] = "scoped"
            values["STREAMING_MEDIAMTX_AUTH_METHOD"] = "http"
            values.setdefault("PHASE34_ROTATION_DRIVER_TOKEN", random_secret(48))
            values.setdefault("PHASE34_MEDIAMTX_CONTROL_USER", "phase34-control-api")
            values.setdefault("PHASE34_MEDIAMTX_CONTROL_PASSWORD", random_secret())
        if PROJECT_PREFIX in {"phase34c4", "phase34c5", "phase34d"} and not config.get("images"):
            if not BASE_IMAGES_FILE.exists():
                raise HarnessError("verified acceptance image manifest is unavailable for reuse")
            prior_images = json.loads(BASE_IMAGES_FILE.read_text(encoding="utf-8"))
            if set(prior_images) != set(JAVA_SERVICES) | {"video-ingest-agent"}:
                raise HarnessError("Phase 3.4C.3 image manifest is incomplete")
            config["images"] = prior_images
            for service, image in prior_images.items():
                suffix = IMAGE_SUFFIX[service]
                values[f"PHASE34_IMAGE_{suffix}"] = image["tag"]
                values[f"PHASE34_CONTEXT_{suffix}"] = image["context_sha256"]
            values["PHASE34_SOURCE_REVISION"] = run(["git", "rev-parse", "HEAD"]).stdout.strip()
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

    project = PROJECT_PREFIX + "-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d%H%M%S")
    used: set[int] = set()
    ports = {"keycloak": choose_port(used), "identity": choose_port(used),
             "camera": choose_port(used), "stream": choose_port(used),
             "websocket": choose_port(used), "agent": choose_port(used), "gateway": choose_port(used),
             "player": choose_port(used), "opensearch": choose_port(used),
             "search": choose_port(used), "recording": choose_port(used),
             "recording_db": choose_port(used)}
    if PROJECT_PREFIX == "phase34f2":
        ports["kafka"] = choose_port(used)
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
    if PROJECT_PREFIX == "phase34f2":
        values["PHASE34_KAFKA_PORT"] = str(ports["kafka"])
        values.update({"PHASE34_APPLICATION_SUBNET": "10.251.0.0/24",
                       "STREAMING_MEDIA_AUTH_SUBNET": "10.251.1.0/29",
                       "STREAMING_MEDIA_AUTH_MEDIAMTX_IP": "10.251.1.2",
                       "STREAMING_MEDIA_AUTH_STREAM_SERVICE_IP": "10.251.1.3"})
    if PROJECT_PREFIX in {"phase34e4", "phase34e5"}:
        app_subnet = "10.249.0.0/24" if PROJECT_PREFIX == "phase34e5" else "10.248.0.0/24"
        media_subnet = "10.249.1.0/29" if PROJECT_PREFIX == "phase34e5" else "10.248.1.0/29"
        media_mtx_ip = "10.249.1.2" if PROJECT_PREFIX == "phase34e5" else "10.248.1.2"
        stream_media_ip = "10.249.1.3" if PROJECT_PREFIX == "phase34e5" else "10.248.1.3"
        values.update({
            "PHASE34_APPLICATION_SUBNET": app_subnet,
            "STREAMING_MEDIA_AUTH_SUBNET": media_subnet,
            "STREAMING_MEDIA_AUTH_MEDIAMTX_IP": media_mtx_ip,
            "STREAMING_MEDIA_AUTH_STREAM_SERVICE_IP": stream_media_ip,
            "STREAMING_MEDIA_CREDENTIALS_MODE": "internal",
            "STREAMING_MEDIAMTX_AUTH_METHOD": "internal",
            "STREAMING_MEDIA_CREDENTIAL_ENCRYPTION_KEY": base64.b64encode(
                secrets.token_bytes(32)).decode(),
        })
        for suffix, tag in E4_REUSED_IMAGE_TAGS.items():
            values[f"PHASE34_IMAGE_{suffix}"] = tag
    if ROTATION_OVERRIDE.is_file():
        values.update({
            "STREAMING_MEDIA_CREDENTIALS_MODE": "scoped",
            "STREAMING_MEDIAMTX_AUTH_METHOD": "http",
            "PHASE34_ROTATION_DRIVER_TOKEN": random_secret(48),
            "PHASE34_MEDIAMTX_CONTROL_USER": "phase34-control-api",
            "PHASE34_MEDIAMTX_CONTROL_PASSWORD": random_secret(),
        })
    # Compose evaluates all service blocks, including services not started yet.
    for key in IMAGE_SUFFIX.values():
        var = f"PHASE34_IMAGE_{key}"
        values[var] = f"surveillance/phase34c3-unbuilt-{key.lower()}:{project}"
        values[f"PHASE34_CONTEXT_{key}"] = "unbuilt"
    values.update({"PHASE34_SOURCE_REVISION": "unbuilt", "PHASE34_BUILD_TIMESTAMP": "unbuilt",
                   "PHASE34_WORKTREE_STATUS": "unbuilt"})
    images: dict[str, dict] = {}
    if PROJECT_PREFIX == "phase34f2":
        # These two components are unchanged by F.2; Camera, Stream and
        # WebSocket images are rebuilt independently for the modified handler.
        reused = {
            "identity-service": "surveillance/phase34c3-identity-service:00a8c7011829907e",
            "video-ingest-agent": "surveillance/phase34c3-video-ingest-agent:6e3c8700a5cc808d",
        }
        for service, tag in reused.items():
            image = docker_image_info(tag)
            if not image:
                raise HarnessError(f"verified reusable image is unavailable for {service}")
            suffix = IMAGE_SUFFIX[service]
            label_digest = image["labels"].get("com.coltrack.acceptance.context-sha256")
            if not label_digest:
                raise HarnessError(f"reusable image fingerprint is missing for {service}")
            values[f"PHASE34_IMAGE_{suffix}"] = tag
            values[f"PHASE34_CONTEXT_{suffix}"] = label_digest
            image.update({"service": service, "tag": tag, "context_sha256": label_digest,
                          "source_revision": image["labels"].get("com.coltrack.acceptance.source-revision"),
                          "build_action": "reused-verified-image"})
            images[service] = image
    if PROJECT_PREFIX in {"phase34c4", "phase34c5", "phase34d"}:
        if not BASE_IMAGES_FILE.exists():
            raise HarnessError("verified acceptance image manifest is unavailable for reuse")
        images = json.loads(BASE_IMAGES_FILE.read_text(encoding="utf-8"))
        if set(images) != set(JAVA_SERVICES) | {"video-ingest-agent"}:
            raise HarnessError("Phase 3.4C.3 image manifest is incomplete")
        for service, image in images.items():
            suffix = IMAGE_SUFFIX[service]
            values[f"PHASE34_IMAGE_{suffix}"] = image["tag"]
            values[f"PHASE34_CONTEXT_{suffix}"] = image["context_sha256"]
        values["PHASE34_SOURCE_REVISION"] = run(["git", "rev-parse", "HEAD"]).stdout.strip()
    config = {"project": project, "ports": ports, "created_at": utc_now(),
              "source_revision": run(["git", "rev-parse", "HEAD"]).stdout.strip(),
              "env_values": values, "phase": "prepared", "images": images}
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


def build(include_optional: bool = False, selected_services: list[str] | None = None) -> None:
    config = load_config()
    context_digest = content_fingerprint(context_files())
    agent_digest = agent_fingerprint()
    revision = run(["git", "rev-parse", "HEAD"]).stdout.strip()
    changed_files = working_tree_changes(context_files())
    worktree_status = "dirty:" + ",".join(changed_files) if changed_files else "clean"
    build_stamp = utc_now()
    values = config["env_values"]
    services = list(selected_services or JAVA_SERVICES.keys())
    if selected_services is None:
        services.append("video-ingest-agent")
    if include_optional:
        services.extend(service for service in OPTIONAL_JAVA_SERVICES if service not in services)
    for service in services:
        suffix = IMAGE_SUFFIX[service]
        digest = agent_digest if service == "video-ingest-agent" else context_digest
        values[f"PHASE34_CONTEXT_{suffix}"] = digest
        family = "phase34f2" if config.get("project", "").startswith("phase34f2-") else (
            "phase34e5" if config.get("project", "").startswith("phase34e5-") else (
            "phase34e4" if config.get("project", "").startswith("phase34e4-") else "phase34c3")
        )
        values[f"PHASE34_IMAGE_{suffix}"] = f"surveillance/{family}-{service}:{digest[:16]}"
    values["PHASE34_SOURCE_REVISION"] = revision
    values["PHASE34_BUILD_TIMESTAMP"] = build_stamp
    values["PHASE34_WORKTREE_STATUS"] = "dirty" if changed_files else "clean"
    images: dict[str, dict] = dict(config.get("images", {}))
    optional_images: dict[str, dict] = dict(config.get("optional_images", {}))
    write_env(values)
    for service in services:
        suffix = IMAGE_SUFFIX[service]
        tag = values[f"PHASE34_IMAGE_{suffix}"]
        digest = values[f"PHASE34_CONTEXT_{suffix}"]
        old = docker_image_info(tag)
        if old and old["labels"].get("com.coltrack.acceptance.context-sha256") == digest:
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
        labels = image.get("labels", {})
        image_source_revision = labels.get("com.coltrack.acceptance.source-revision")
        image.update({"service": service, "tag": tag, "source_revision": image_source_revision,
                      "harness_revision": revision,
                      "context_sha256": digest, "working_tree_status": worktree_status,
                      "working_tree_changed_files": changed_files,
                      "build_context": "agents/video-ingest-agent" if service == "video-ingest-agent" else ". (Dockerfile.service)",
                      "dockerfile": "agents/video-ingest-agent/Dockerfile" if service == "video-ingest-agent" else "Dockerfile.service",
                      "build_timestamp": image["labels"].get("com.coltrack.acceptance.built-at", build_stamp)})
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
                    preconditions: list[str] | None = None,
                    details: dict | None = None) -> None:
    record = {
        "scenario_id": scenario, "execution_timestamp": utc_now(),
        "compose_project": config.get("project"),
        "source_revision": config.get("source_revision"),
        "image_provenance": {name: {"tag": item.get("tag"), "id": item.get("id"),
                                     "context_sha256": item.get("context_sha256"),
                                     "source_revision": item.get("source_revision")}
                              for name, item in {**config.get("images", {}),
                                                 **config.get("optional_images", {})}.items()},
        "preconditions": preconditions or [], "expected_result": expected,
        "observed_result": observed, "duration_seconds": round(time.monotonic() - started, 3),
        "evidence_references": refs or [], "status": status,
    }
    if details:
        record.update(details)
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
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


def http_bytes(url: str, *, method: str = "GET", payload: dict | None = None,
               timeout: int = 12) -> tuple[int, bytes]:
    headers = {"Accept": "*/*"}
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode()
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with LOCAL_HTTP_OPENER.open(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise HarnessError(f"HTTP media request failed ({type(error).__name__}) for {urllib.parse.urlsplit(url).path}") from error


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


def kafka_topic_end_offset(config: dict, topic: str, partition: int = 0) -> int:
    output = kafka_exec(config, "kafka-get-offsets.sh", ["--bootstrap-server", "kafka:29092",
                         "--topic", topic, "--time", "-1"], timeout=20).stdout
    pairs = re.findall(rf"^{re.escape(topic)}:(\d+):(\d+)\s*$", output, re.MULTILINE)
    offsets = {int(part): int(offset) for part, offset in pairs}
    if partition not in offsets:
        raise HarnessError(f"Kafka topic partition unavailable for {topic}")
    return offsets[partition]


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
    services = ["mediamtx", "video-ingest-agent", "identity-service", "camera-service",
                "stream-service"]
    # Rotation acceptance does not exercise WebSockets. The maintained profile
    # may reference a placeholder image for that service; keep this deployment
    # minimal and avoid pulling/building an unrelated component.
    if not ROTATION_OVERRIDE.is_file():
        services.append("websocket-service")
    if ROTATION_OVERRIDE.is_file():
        services.append("camera-gateway")
    compose(config, "up", "-d", "--no-build", *services)
    ports = config["ports"]
    checks = {
        "identity-service": (f"http://127.0.0.1:{ports['identity']}/actuator/health", {200}),
        # Camera Service intentionally has no Actuator dependency. A 401 from
        # its authenticated list route proves that Spring has completed startup
        # and the expected security filter chain is serving requests.
        "camera-service": (f"http://127.0.0.1:{ports['camera']}/api/cameras", {401}),
        "video-ingest-agent": (f"http://127.0.0.1:{ports['agent']}/ready", {200}),
    }
    if not ROTATION_OVERRIDE.is_file():
        checks["websocket-service"] = (f"http://127.0.0.1:{ports['websocket']}/actuator/health", {200})
    if not ROTATION_OVERRIDE.is_file():
        checks["stream-service"] = (f"http://127.0.0.1:{ports['stream']}/actuator/health", {200})
    else:
        checks["camera-gateway"] = (f"http://127.0.0.1:{ports['gateway']}/api/v1/cameras", {401})
    for name, (url, expected) in checks.items():
        try:
            wait_for_http(url, expected=expected, timeout=300)
        except HarnessError as error:
            raise HarnessError(f"{name} readiness check failed for {urllib.parse.urlsplit(url).path}") from error
    if ROTATION_OVERRIDE.is_file():
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            result = compose(config, "exec", "-T", "stream-service", "curl", "--fail", "--silent",
                             "http://localhost:8094/actuator/health", check=False)
            if result.returncode == 0:
                checks["stream-service"] = ("internal-container-health", {200})
                break
            time.sleep(2)
        else:
            raise HarnessError("stream-service internal health check failed")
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


def ensure_identity_fixtures(config: dict, *, include_runtime_kafka: bool = False) -> dict:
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
    camera_keys = ["A", "B"]
    if include_runtime_kafka:
        # FREE acceptance tenants have a two-Camera limit; two isolated extras
        # provide unique negative-case log targets without changing that quota.
        camera_keys.extend(["A-KAFKA-01", "B-KAFKA-02"])
    for camera_key in camera_keys:
        suffix = camera_key[0]
        token = users[suffix]["access_token"]
        tenant_id = tenants[suffix]["id"]
        camera_label = (f"Phase 3.4C.3 Camera {camera_key}" if camera_key in {"A", "B"}
                        else f"Phase 3.4C.4 Camera {camera_key}")
        idempotency_key = (f"phase34c3-camera-{camera_key.lower()}" if camera_key in {"A", "B"}
                           else f"phase34c4-camera-{camera_key.lower()}")
        payload = {"name": camera_label, "lbsLocationId": None,
                   "categoryId": None, "rtspUrl": f"rtsp://127.0.0.1:1/phase34c3-{suffix.lower()}",
                   "rtspUsername": None, "rtspPassword": None, "rtspUrlFormat": "STANDARD",
                   "videoProcessingMode": "COPY", "autoStart": False}
        code, camera = host_http(camera_base + "/api/cameras", token=token, method="POST", payload=payload,
                                 extra_headers={"X-Tenant-ID": tenant_id,
                                                "Idempotency-Key": idempotency_key})
        if code not in (200, 201) or not isinstance(camera, dict) or not camera.get("id"):
            raise HarnessError(f"Camera API creation failed for tenant {suffix}")
        cameras[camera_key] = {"id": camera["id"], "tenant_id": tenant_id}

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
    for suffix, camera in fixture["cameras"].items():
        camera_id = camera["id"]
        tenant_id = camera["tenant_id"]
        tenant_key = next((key for key, tenant in fixture["tenants"].items()
                           if tenant["id"] == tenant_id), None)
        if tenant_key is None:
            raise HarnessError("Camera fixture references an unknown tenant")
        sql = ("SELECT count(*) FROM cameras c JOIN identity.tenants t ON t.id=c.tenant_id "
               f"WHERE c.id='{camera_id}' AND c.tenant_id='{tenant_id}';")
        camera = compose(config, "exec", "-T", "streaming-postgres", "psql", "-X", "-q", "-A", "-t",
                         "-U", "streaming_admin", "-d", "streaming", "-c", sql)
        identity_sql = ("SELECT count(*) FROM identity.tenant_memberships m "
                        "JOIN identity.users u ON u.id=m.user_id "
                        f"WHERE m.tenant_id='{tenant_id}' AND u.subject='{fixture['users'][tenant_key]['subject']}' "
                        "AND m.status='ACTIVE' AND m.role_code='OWNER';")
        membership = compose(config, "exec", "-T", "streaming-postgres", "psql", "-X", "-q", "-A", "-t",
                             "-U", "streaming_admin", "-d", "streaming", "-c", identity_sql)
        results[suffix] = camera.stdout.strip() == "1" and membership.stdout.strip() == "1"
    if not all(results.values()):
        raise HarnessError("isolated PostgreSQL owner/membership assertions failed")
    return results


def camera_status(config: dict, camera_id: str) -> str:
    return camera_state(config, camera_id)[0]


def camera_state(config: dict, camera_id: str) -> tuple[str, str]:
    sql = f"SELECT status, COALESCE(last_status_changed_at::text, '') FROM cameras WHERE id='{camera_id}';"
    result = compose(config, "exec", "-T", "streaming-postgres", "psql", "-X", "-q", "-A", "-t",
                     "-U", "streaming_admin", "-d", "streaming", "-c", sql)
    values = result.stdout.strip().split("|")
    if len(values) != 2 or values[0] not in {"ONLINE", "OFFLINE", "ERROR"}:
        raise HarnessError("Camera status query returned no recognized status")
    return values[0], values[1]


def acceptance_event(config: dict, fixture: dict, *, scenario: str, camera_suffix: str,
                     mode: str, status: str = "started", tenant_claim: str | None = None,
                     resource_id: str | None = None) -> dict:
    camera_id = fixture["cameras"][camera_suffix]["id"]
    event_id = str(uuid.uuid4())
    correlation_id = f"phase34c4-{scenario.lower()}-{uuid.uuid4().hex}"
    created = dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    if status == "stopped":
        payload = {"eventId": event_id, "cameraId": camera_id, "stoppedAt": created}
        event_type = "StreamStoppedEvent"
    elif status == "failed":
        payload = {"eventId": event_id, "cameraId": camera_id,
                   "reason": "phase34c4 synthetic failure", "failedAt": created}
        event_type = "StreamFailedEvent"
    else:
        payload = {"eventId": event_id, "cameraId": camera_id,
                   "hlsUrl": "http://127.0.0.1:1/phase34c4/index.m3u8", "startedAt": created}
        event_type = "StreamStartedEvent"
    headers: dict = {"eventId": event_id, "eventType": event_type,
                     "resourceId": resource_id or camera_id, "correlationId": correlation_id,
                     "eventCreatedAt": created}
    if mode in {"v1", "missing-tenant", "partial", "unsupported", "wrong-tenant"}:
        headers["schemaVersion"] = 1
    if tenant_claim is not None:
        headers["tenantId"] = tenant_claim
    source_offset = kafka_topic_end_offset(config, "stream.events", 0)
    published = publish_record(config, {
        "topic": "stream.events", "key": camera_id, "mode": mode,
        "typeId": f"com.coltrack.events.{event_type}",
        "metadata": headers, "payload": payload,
    }, allow_application_topics=True)
    deadline = time.monotonic() + 5
    observed_end = kafka_topic_end_offset(config, "stream.events", 0)
    while observed_end <= source_offset and time.monotonic() < deadline:
        time.sleep(0.1)
        observed_end = kafka_topic_end_offset(config, "stream.events", 0)
    if observed_end != source_offset + 1:
        raise HarnessError("isolated stream.events publication did not append exactly one record")
    return {"topic": published["topic"], "partition": published["partition"],
            "offset": source_offset, "key": camera_id, "event_id": event_id,
            "correlation_id": None if mode == "partial" else correlation_id,
            "payload_event_type": event_type, "metadata_mode": mode}


def wait_camera_status(config: dict, camera_id: str, expected: str, timeout: float = 15) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if camera_status(config, camera_id) == expected:
            return True
        time.sleep(0.4)
    return False


def recent_camera_log(config: dict, camera_id: str, needle: str, timeout: float = 8) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = compose(config, "logs", "--no-color", "--since=20s", "camera-service", check=False)
        if result.returncode == 0 and camera_id in result.stdout and needle in result.stdout:
            return True
        time.sleep(0.5)
    return False


def dlt_observed(config: dict, event_id: str, correlation_id: str | None,
                 source_offset: int, timeout_ms: int = 20_000) -> dict:
    # Account for the application's bounded retries and asynchronous DLT publication.
    observed = read_records(config, "stream.events.DLT", timeout_ms=timeout_ms, max_messages=200,
                            event_id=event_id, correlation_id=correlation_id,
                            allow_application_topics=True)
    if not observed["event_id_matched"] or not observed["correlation_id_matched"]:
        raise HarnessError("unique rejected record was not observed in the application DLT")
    positions = observed["event_id_match_positions"]
    if (observed["event_id_header_match_count"] != 1 or len(positions) != 1):
        raise HarnessError("DLT eventId header did not resolve to exactly one partition and offset")
    original_offsets = observed["event_id_dlt_original_offsets"]
    if original_offsets != [source_offset]:
        raise HarnessError("DLT original-offset header did not match the rejected source record")
    return {"topic": "stream.events.DLT", "match_count": observed["event_id_match_count"],
            "partition": positions[0]["partition"] if len(positions) == 1 else None,
            "offset": positions[0]["offset"] if len(positions) == 1 else None,
            "original_topic": "stream.events", "original_partition": 0,
            "original_offset": original_offsets[0],
            "event_id_header_matched": True,
            "correlation_header_present": correlation_id is not None}


def verify_kafka_topic_offset(config: dict, expected_end_offset: int) -> dict:
    described = kafka_exec(config, "kafka-topics.sh", ["--bootstrap-server", "kafka:29092",
                         "--describe", "--topic", "stream.events"], timeout=20).stdout
    if "PartitionCount: 1" not in described:
        raise HarnessError("fresh stream.events topic is not the expected single partition")
    offsets = kafka_exec(config, "kafka-get-offsets.sh", ["--bootstrap-server", "kafka:29092",
                         "--topic", "stream.events", "--time", "-1"], timeout=20).stdout
    pairs = re.findall(r"^stream\.events:(\d+):(\d+)\s*$", offsets, re.MULTILINE)
    if pairs != [("0", str(expected_end_offset))]:
        raise HarnessError("stream.events topic end offset does not match the staged acceptance baseline")
    return {"topic": "stream.events", "partitions": [0], "end_offsets": {"0": expected_end_offset}}


def run_kafka_scenario(config: dict, fixture: dict, scenario: str, *, camera_suffix: str,
                       mode: str, expected_status: str, event_status: str = "started",
                       claim_suffix: str | None = None, resource_mismatch: bool = False,
                       rejection_log: str | None = None, expect_dlt: bool = False,
                       positive: bool = False) -> bool:
    started = time.monotonic()
    camera_id = fixture["cameras"][camera_suffix]["id"]
    owner = fixture["cameras"][camera_suffix]["tenant_id"]
    before_status, before_changed_at = camera_state(config, camera_id)
    before_owner = owner
    tenant_claim = fixture["tenants"][claim_suffix]["id"] if claim_suffix else (
        owner if mode == "v1" else None)
    mismatch_id = str(uuid.uuid4()) if resource_mismatch else None
    event: dict | None = None
    dlt_evidence: dict | None = None
    try:
        event = acceptance_event(config, fixture, scenario=scenario, camera_suffix=camera_suffix,
                                 mode=mode, status=event_status, tenant_claim=tenant_claim,
                                 resource_id=mismatch_id)
        if positive:
            end = time.monotonic() + 15
            after_status, after_changed_at = camera_state(config, camera_id)
            while time.monotonic() < end and (after_status != expected_status or after_changed_at == before_changed_at):
                time.sleep(0.4)
                after_status, after_changed_at = camera_state(config, camera_id)
            status_ok = after_status == expected_status and after_changed_at != before_changed_at
            # A persisted status mutation is the business side effect; the source event is
            # correlated through the payload eventId, while the outgoing event has a new ID.
            if not status_ok:
                raise HarnessError("expected persisted Camera status side effect was not observed")
        else:
            if expect_dlt:
                # KAFKA-07 intentionally omits correlationId; its unique eventId is the
                # correlation key. Requiring the absent header made the previous harness
                # reject a matching DLT record as a false negative.
                dlt_evidence = dlt_observed(config, event["event_id"],
                                             None if mode == "partial" else event["correlation_id"],
                                             event["offset"])
            elif rejection_log:
                if not recent_camera_log(config, camera_id, rejection_log):
                    raise HarnessError("consumer did not emit the expected sanitized rejection/receipt log")
            # For the cross-tenant and malformed/resource cases, the persisted status must
            # remain byte-for-byte the known baseline throughout the bounded window.
            time.sleep(3.0)
            if camera_state(config, camera_id) != (before_status, before_changed_at):
                raise HarnessError("rejected event changed persisted Camera status")
        if not persisted_ownership(config, fixture)[camera_suffix]:
            raise HarnessError("persisted Camera tenant ownership changed")
        observed = (f"status={camera_status(config, camera_id)}; ownership_unchanged=true; "
                    f"consumer_evidence={'DLT' if expect_dlt else 'sanitized application log or status write'}")
        append_evidence(config, scenario, "PASSED", expected_status, observed, started,
                        refs=["isolated Streaming PostgreSQL read-only status/ownership query",
                              "application consumer log or stream.events.DLT"],
                        preconditions=[f"camera={camera_id}", f"tenant={owner}",
                                       f"baseline_status={before_status}"],
                        details={"kafka_topic": event["topic"], "kafka_partition": event["partition"],
                                 "kafka_offset": event["offset"],
                                 "kafka_key": event["key"], "event_id": event["event_id"],
                                 "correlation_id": event["correlation_id"],
                                 "payload_event_type": event["payload_event_type"],
                                 "metadata_mode": event["metadata_mode"],
                                 "persisted_owner_tenant_id": before_owner,
                                 "persisted_status_before": before_status,
                                 "persisted_status_after": camera_state(config, camera_id)[0],
                                 "observation_window_seconds": 3 if not positive else 15,
                                 "dlt_evidence": dlt_evidence})
        print(f"{scenario}: PASSED")
        return True
    except Exception as error:
        append_evidence(config, scenario, "FAILED", expected_status,
                        f"{type(error).__name__}: {error}", started,
                        refs=["isolated Streaming PostgreSQL and application consumer evidence"],
                        preconditions=[f"camera={camera_id}", f"tenant={owner}",
                                       f"baseline_status={before_status}"],
                        details=({"kafka_topic": event["topic"], "kafka_partition": event["partition"],
                                  "kafka_offset": event["offset"],
                                  "kafka_key": event["key"], "event_id": event["event_id"],
                                  "correlation_id": event["correlation_id"]} if event else None))
        print(f"{scenario}: FAILED ({type(error).__name__})")
        return False


def kafka_acceptance(*, first_only: bool = False, remaining_only: bool = False,
                     selected_scenarios: list[str] | None = None) -> bool:
    config = load_config()
    if remaining_only or selected_scenarios:
        if not EVIDENCE_FILE.exists():
            print("Kafka scenarios: BLOCKED (KAFKA-01 has no passing evidence)", file=sys.stderr)
            return False
        prior = []
        for line in EVIDENCE_FILE.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if item.get("scenario_id") == "KAFKA-01" and item.get("compose_project") == config["project"]:
                prior.append(item.get("status"))
        substantive_prior = [status for status in prior if status != "BLOCKED"]
        if not substantive_prior or substantive_prior[-1] != "PASSED":
            print("Kafka scenarios: BLOCKED (latest KAFKA-01 result is not PASSED)", file=sys.stderr)
            return False
        if selected_scenarios:
            for scenario in selected_scenarios:
                latest = []
                for line in EVIDENCE_FILE.read_text(encoding="utf-8").splitlines():
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if item.get("scenario_id") == scenario and item.get("compose_project") == config["project"]:
                        latest.append(item.get("status"))
                if "FAILED" not in latest or latest[-1] not in ("FAILED", "BLOCKED"):
                    print(f"{scenario}: BLOCKED (selective retry requires a prior FAILED result)", file=sys.stderr)
                    return False
    baseline_unrelated = unrelated_running_state(config)
    fixtures: dict | None = None
    ready = False
    results: list[bool] = []
    try:
        start_infrastructure(config)
        start_applications(config)
        verify_image_provenance(config)
        fixture_state = ensure_identity_fixtures(config, include_runtime_kafka=True)
        fixtures = fixture_state["fixture"]
        if not all(persisted_ownership(config, fixtures).values()):
            raise HarnessError("tenant fixtures failed persisted ownership verification")
        topic_started = time.monotonic()
        if selected_scenarios:
            published = set()
            for line in EVIDENCE_FILE.read_text(encoding="utf-8").splitlines():
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if item.get("compose_project") == config["project"] and item.get("kafka_topic") == "stream.events":
                    event_id = item.get("event_id")
                    if event_id:
                        published.add(event_id)
            expected_offset = len(published)
        else:
            expected_offset = 1 if remaining_only else 0
        topic_state = verify_kafka_topic_offset(config, expected_offset)
        topic_scenario = ("KAFKA-RETRY-TOPIC-BASELINE" if selected_scenarios else
                          "KAFKA-01-TOPIC-BASELINE" if remaining_only else "KAFKA-00-TOPIC-CLEAN")
        append_evidence(config, topic_scenario, "PASSED",
                        f"stream.events has one partition at staged end offset {expected_offset}",
                        f"stream.events partition 0 end offset is {expected_offset} before the next event publication",
                        topic_started, refs=["kafka-topics --describe", "kafka-get-offsets -1"],
                        details={"kafka_topic": topic_state["topic"], "kafka_partition": 0,
                                 "end_offset": expected_offset})
        ready = True
        # The sequence creates known positive baselines before every negative case.
        sequence = [
            ("KAFKA-01", "A", "legacy", "ONLINE", "started", None, False, None, False, True),
            ("KAFKA-02", "B", "legacy-correlation", "ERROR", "failed", None, False, None, False, True),
            ("KAFKA-03", "A", "v1", "ONLINE", "started", None, False, None, False, True),
            ("KAFKA-04", "B", "v1", "OFFLINE", "stopped", None, False, None, False, True),
            ("KAFKA-05-CONTROL", "A-KAFKA-01", "v1", "OFFLINE", "stopped", None, False, None, False, True),
            ("KAFKA-05", "A-KAFKA-01", "wrong-tenant", "OFFLINE", "started", "B", False,
             "Received stream event type=StreamStartedEvent", False, False),
            ("KAFKA-06-CONTROL", "B-KAFKA-02", "v1", "ERROR", "failed", None, False, None, False, True),
            ("KAFKA-06", "B-KAFKA-02", "missing-tenant", "ERROR", "started", None, False,
             "without tenant metadata", False, False),
            ("KAFKA-07", "A", "partial", "ONLINE", "started", None, False, None, True, False),
            ("KAFKA-08", "B", "unsupported", "OFFLINE", "started", None, False, None, True, False),
            ("KAFKA-09", "A", "v1", "ONLINE", "started", None, True,
             "inconsistent metadata", False, False),
            ("KAFKA-10", "B", "v1", "ONLINE", "started", None, False, None, False, True),
        ]
        if selected_scenarios:
            sequence = [row for row in sequence if row[0] in selected_scenarios]
        elif first_only:
            sequence = [sequence[0]]
        elif remaining_only:
            sequence = sequence[1:]
        for scenario, camera, mode, status, event_status, claim, res_mismatch, reject_log, dlt, positive in sequence:
            results.append(run_kafka_scenario(config, fixtures, scenario,
                           camera_suffix=camera, mode=mode, expected_status=status,
                           event_status=event_status, claim_suffix=claim,
                           resource_mismatch=res_mismatch, rejection_log=reject_log,
                           expect_dlt=dlt, positive=positive))
        if selected_scenarios and "KAFKA-07" in selected_scenarios and results and results[-1]:
            results.append(run_kafka_scenario(config, fixtures, "KAFKA-07-RECOVERY",
                           camera_suffix="B", mode="v1", expected_status="ERROR",
                           event_status="failed", positive=True))
    except Exception as error:
        print(f"KAFKA-01—KAFKA-10: BLOCKED ({type(error).__name__})", file=sys.stderr)
    finally:
        if not ready:
            for scenario in [f"KAFKA-{number:02d}" for number in range(1, 11)]:
                append_evidence(config, scenario, "BLOCKED", "Runtime readiness and tenant fixtures",
                                "Application images, Kafka or isolated fixture preconditions were unavailable",
                                time.monotonic())
        try:
            stop_and_verify(config, baseline_unrelated)
        except Exception as error:
            print(f"dedicated project stop verification failed: {type(error).__name__}", file=sys.stderr)
            return False
    required_count = len(selected_scenarios) + (1 if "KAFKA-07" in selected_scenarios else 0) \
        if selected_scenarios else 1 if first_only else 11 if remaining_only else 12
    return ready and len(results) == required_count and all(results)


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


def websocket_fanout_case(config: dict, fixture_state: dict, *, mode: str,
                          scenario: str) -> dict:
    fixture = fixture_state["fixture"]
    owner = fixture["tenants"]["A"]["id"]
    other = fixture["tenants"]["B"]["id"]
    camera_id = fixture["cameras"]["A"]["id"]
    event_id = str(uuid.uuid4())
    correlation_id = str(uuid.uuid4())
    reason = "synthetic-redaction-probe"
    node_options = {"brokerUrl": f"ws://127.0.0.1:{config['ports']['websocket']}/ws",
                    "timeoutMs": 15000, "observationMs": 3500,
                    "identities": [
                        {"tenantId": owner, "accessToken": fixture_state["tokens"]["A"]},
                        {"tenantId": other, "accessToken": fixture_state["tokens"]["B"]}]}
    client_script = ROOT / "scripts/phase34-acceptance/stomp-smoke.mjs"
    process = subprocess.Popen(["node", str(client_script)], cwd=ROOT,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
    try:
        assert process.stdin is not None and process.stdout is not None
        process.stdin.write(json.dumps(node_options))
        process.stdin.close()
        process.stdin = None
        ready = process.stdout.readline().strip()
        if ready != "READY":
            process.kill()
            _, stderr = process.communicate(timeout=5)
            raise HarnessError("authenticated tenant STOMP subscriptions did not become ready")
        claim = owner if mode == "v1" else other if mode == "wrong-tenant" else None
        payload = {"cameraId": camera_id, "status": "ERROR", "reason": reason,
                   "changedAt": utc_now()}
        metadata = {"eventId": event_id, "eventType": "CameraStatusEventWs",
                    "schemaVersion": 1, "resourceId": camera_id,
                    "correlationId": correlation_id}
        if claim:
            metadata["tenantId"] = claim
        published = publish_record(config, {
            "topic": "camera.websocket.events", "key": camera_id,
            "mode": "legacy" if mode == "legacy" else mode,
            "typeId": "com.coltrack.events.websocket.CameraStatusEventWs",
            "metadata": metadata, "payload": payload,
        }, allow_application_topics=True)
        stdout, stderr = process.communicate(timeout=20)
        if process.returncode:
            raise HarnessError("STOMP observation failed during bounded fanout window")
        observation = json.loads(stdout.strip().splitlines()[-1])["observations"]
    except (OSError, subprocess.TimeoutExpired, IndexError, json.JSONDecodeError) as error:
        if process.poll() is None:
            process.kill()
        raise HarnessError("isolated STOMP fanout observation failed") from error
    owner_messages = observation.get(owner, [])
    other_messages = observation.get(other, [])
    if mode == "wrong-tenant":
        if owner_messages or other_messages:
            raise HarnessError("forged tenant claim produced an STOMP message")
    else:
        if len(owner_messages) != 1 or other_messages:
            raise HarnessError("status event did not reach only the persisted owner's tenant")
        item = owner_messages[0]
        body = item.get("body", {})
        expected_destination = f"/topic/tenants/{owner}/cameras/status"
        if (item.get("destination") != expected_destination or body.get("cameraId") != camera_id
                or body.get("status") != "ERROR" or body.get("reason") is not None):
            raise HarnessError("delivered status event destination or redaction was incorrect")
    return {"scenario": scenario, "mode": mode, "topic": "camera.websocket.events",
            "event_id": event_id, "camera_id": camera_id,
            "persisted_owner_tenant_id": owner, "other_tenant_id": other,
            "owner_delivery_count": len(owner_messages),
            "other_delivery_count": len(other_messages),
            "destination": (f"/topic/tenants/{owner}/cameras/status"
                            if owner_messages else None),
            "sensitive_reason_redacted": mode == "wrong-tenant" or
                owner_messages[0]["body"].get("reason") is None,
            "raw_payload_recorded": False, "credentials_recorded": False,
            "kafka_partition": published["partition"]}


def websocket_fanout_acceptance() -> bool:
    config = load_config()
    unrelated = unrelated_running_state(config)
    results: list[bool] = []
    stop_ok = False
    try:
        image_ok, _ = record_run(config, "WS-ENV-00", "C.4 manifest image IDs match preserved local images",
                                 lambda: verify_image_provenance(config),
                                 refs=[str(IMAGES_FILE)])
        results.append(image_ok)
        if image_ok:
            infra_ok, _ = record_run(config, "WS-ENV-01", "Fresh isolated broker and tenant database are ready",
                                     lambda: start_infrastructure(config),
                                     refs=["isolated C.5 Compose project"])
            results.append(infra_ok)
        else:
            infra_ok = False
        if infra_ok:
            apps_ok, _ = record_run(config, "WS-ENV-02", "Current acceptance applications are ready",
                                    lambda: start_applications(config),
                                    refs=["verified C.4 content-fingerprint images"])
            results.append(apps_ok)
        else:
            apps_ok = False
        if apps_ok:
            fixture_ok, fixture_state = record_run(
                config, "WS-ENV-03", "Synthetic tenant fixtures and persisted Camera ownership are ready",
                lambda: _websocket_fixtures(config),
                refs=["Identity and Camera APIs", "isolated PostgreSQL ownership assertions"],
                observed="Two synthetic tenant identities, OWNER memberships and tenant-owned Cameras verified; credential values not recorded")
            results.append(fixture_ok)
            if fixture_ok:
                for scenario, mode in (("WS-01", "v1"), ("WS-02", "wrong-tenant"),
                                       ("WS-03", "legacy")):
                    passed, _ = record_run(
                        config, scenario,
                        "Only the persisted Camera owner's authenticated STOMP session receives a sanitized event",
                        lambda scenario=scenario, mode=mode: websocket_fanout_case(
                            config, fixture_state, mode=mode, scenario=scenario),
                        refs=["camera.events Kafka consumer", "authenticated tenant STOMP subscriptions"])
                    results.append(passed)
    finally:
        stop_ok, _ = record_run(config, "WS-ENV-04", "Stopping C.5 leaves unrelated containers unchanged",
                                lambda: stop_and_verify(config, unrelated),
                                refs=["isolated Compose project labels", "C.5 volumes preserved"])
    return bool(results) and all(results) and stop_ok


def _websocket_fixtures(config: dict) -> dict:
    fixture_state = ensure_identity_fixtures(config)
    persisted_ownership(config, fixture_state["fixture"])
    # Keep access tokens in memory only. The public evidence records fixture IDs.
    return fixture_state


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


def media_path_acceptance() -> bool:
    config = load_config()
    if not config.get("project", "").startswith("phase34d-"):
        raise HarnessError("media path acceptance requires a phase34d project")
    fixture = json.loads(FIXTURES_FILE.read_text(encoding="utf-8"))
    users = {suffix: user_token(config, f"phase34-user-{suffix.lower()}",
                                config["env_values"][f"PHASE34_USER_{suffix}_PASSWORD"])["access_token"]
             for suffix in ("A", "B")}
    camera_base = f"http://127.0.0.1:{config['ports']['camera']}"
    stream_base = f"http://127.0.0.1:{config['ports']['stream']}"
    media = config["env_values"]

    def operation() -> dict:
        start_applications(config)
        publisher_id = compose(config, "ps", "-q", "video-ingest-agent").stdout.strip()
        if not publisher_id:
            raise HarnessError("isolated ingest-agent container is unavailable")
        sources: dict[str, str] = {}
        broadcasts: dict[str, dict] = {}
        for suffix in ("A", "B"):
            owner = fixture["tenants"][suffix]["id"]
            camera = fixture["cameras"][suffix]["id"]
            source_id = str(uuid.uuid4())
            sources[suffix] = source_id
            source_path = f"{owner}/{source_id}"
            config["env_values"][f"PHASE34_MEDIA_SOURCE_{suffix}_PATH"] = source_path
        write_env(config["env_values"])
        write_private(CONFIG_FILE, json.dumps(config, indent=2) + "\n")
        compose(config, "up", "-d", "phase34d-media-publisher-a", "phase34d-media-publisher-b", timeout=120)
        time.sleep(3)
        # Repeated acceptance on the same dedicated project can find persisted
        # Broadcasts whose StreamManager workers still hold an earlier Camera
        # RTSP source URL. Release those shared Broadcast consumers before
        # replacing the synthetic source, then reacquire them below.
        for suffix, visibility in (("A", "PUBLIC"), ("B", "PRIVATE")):
            owner = fixture["tenants"][suffix]["id"]
            camera = fixture["cameras"][suffix]["id"]
            code, broadcast = host_http(stream_base + "/api/broadcasts", token=users[suffix],
                                        method="POST", payload={"cameraId": camera, "visibility": visibility},
                                        extra_headers={"X-Tenant-ID": owner})
            if code not in (200, 201) or not isinstance(broadcast, dict):
                raise HarnessError(f"Broadcast fixture creation failed for tenant {suffix}: HTTP {code}")
            code, _ = host_http(stream_base + f"/api/broadcasts/{broadcast['id']}/enabled",
                                token=users[suffix], method="PUT", payload={"enabled": False},
                                extra_headers={"X-Tenant-ID": owner})
            if code != 200:
                raise HarnessError(f"Broadcast quiesce failed for tenant {suffix}: HTTP {code}")
            broadcasts[suffix] = broadcast
        stop_deadline = time.monotonic() + 30
        pending_cameras = set(("A", "B"))
        while pending_cameras and time.monotonic() < stop_deadline:
            for suffix in tuple(pending_cameras):
                owner = fixture["tenants"][suffix]["id"]
                camera = fixture["cameras"][suffix]["id"]
                code, _ = host_http(stream_base + f"/api/streams/{camera}", token=users[suffix],
                                    extra_headers={"X-Tenant-ID": owner})
                if code == 404:
                    pending_cameras.remove(suffix)
                elif code != 200:
                    raise HarnessError(f"Stream worker release check failed for tenant {suffix}: HTTP {code}")
            if pending_cameras:
                time.sleep(0.5)
        if pending_cameras:
            raise HarnessError("Broadcast workers did not release their shared stream leases before fixture replacement")
        for suffix in ("A", "B"):
            source_id = sources[suffix]
            owner = fixture["tenants"][suffix]["id"]
            source_path = f"{owner}/{source_id}"
            read_user = urllib.parse.quote(media["STREAMING_MEDIA_READ_USER"], safe="")
            read_pass = urllib.parse.quote(media["STREAMING_MEDIA_READ_PASSWORD"], safe="")
            camera_rtsp = f"rtsp://{read_user}:{read_pass}@mediamtx:8554/{source_path}"
            camera = fixture["cameras"][suffix]["id"]
            owner = fixture["tenants"][suffix]["id"]
            camera_payload = {"name": f"Phase 3.4D Camera {suffix}", "lbsLocationId": None,
                              "categoryId": None, "rtspUrl": camera_rtsp, "rtspUsername": None,
                              "rtspPassword": None, "rtspUrlFormat": "STANDARD",
                              "videoProcessingMode": "COPY", "autoStart": False}
            code, _ = host_http(camera_base + f"/api/cameras/{camera}", token=users[suffix],
                                method="PUT", payload=camera_payload,
                                extra_headers={"X-Tenant-ID": owner})
            if code != 200:
                raise HarnessError(f"Camera RTSP fixture update failed for tenant {suffix}: HTTP {code}")

        for suffix, visibility in (("A", "PUBLIC"), ("B", "PRIVATE")):
            owner = fixture["tenants"][suffix]["id"]
            broadcast = broadcasts[suffix]
            code, _ = host_http(stream_base + f"/api/broadcasts/{broadcast['id']}/enabled",
                                token=users[suffix], method="PUT", payload={"enabled": True},
                                extra_headers={"X-Tenant-ID": owner})
            if code != 200:
                raise HarnessError(f"Broadcast enable failed for tenant {suffix}: HTTP {code}")
            broadcasts[suffix] = broadcast

        unauthorized_private_credential = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
        unauthorized_private_status, _ = host_http(
            stream_base + f"/api/playback/{broadcasts['B']['publicId']}/session",
            method="POST", payload={"credential": unauthorized_private_credential})
        if unauthorized_private_status != 401:
            raise HarnessError(f"unauthorized PRIVATE playback admission was not rejected: HTTP {unauthorized_private_status}")

        credentials = {suffix: base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
                       for suffix in ("A", "B")}
        admissions: dict[str, dict] = {}
        for suffix in ("A", "B"):
            public_id = broadcasts[suffix]["publicId"]
            owner = fixture["tenants"][suffix]["id"]
            token = users[suffix] if suffix == "B" else None
            code, admission = host_http(stream_base + f"/api/playback/{public_id}/session", token=token,
                                        method="POST", payload={"credential": credentials[suffix]},
                                        extra_headers={"X-Tenant-ID": owner} if token else None)
            if code != 200 or not isinstance(admission, dict):
                raise HarnessError(f"protected playback admission failed for tenant {suffix}: HTTP {code}")
            if not admission.get("sessionId") or not admission.get("token"):
                raise HarnessError(f"OIDC playback admission omitted persistent session/grant fields for tenant {suffix}")
            try:
                encoded_payload = admission["token"].split(".", 1)[0]
                encoded_payload += "=" * (-len(encoded_payload) % 4)
                grant_fields = base64.urlsafe_b64decode(encoded_payload.encode()).decode().split(".")
            except (ValueError, IndexError):
                raise HarnessError(f"playback grant payload was malformed for tenant {suffix}")
            if (len(grant_fields) != 6 or grant_fields[0] != broadcasts[suffix]["id"]
                    or grant_fields[3] != owner or grant_fields[5] != admission["sessionId"]):
                raise HarnessError(f"playback grant was not bound to its Broadcast, owner and viewer session for tenant {suffix}")
            admissions[suffix] = admission

        hls_status: dict[str, int] = {}
        media_playlist_status: dict[str, int] = {}
        segment_status: dict[str, int] = {}
        segment_bytes: dict[str, int] = {}
        renewals: dict[str, int] = {"A": 0, "B": 0}
        last_media_error: str | None = None
        for suffix in ("A", "B"):
            deadline = time.monotonic() + 180
            next_renewal = 0.0
            while time.monotonic() < deadline:
                now = time.monotonic()
                if now >= next_renewal:
                    owner = fixture["tenants"][suffix]["id"]
                    token = users[suffix] if suffix == "B" else None
                    code, renewed = host_http(
                        stream_base + f"/api/playback/{broadcasts[suffix]['publicId']}/session",
                        token=token, method="POST", payload={"credential": credentials[suffix]},
                        extra_headers={"X-Tenant-ID": owner} if token else None)
                    if code != 200 or not isinstance(renewed, dict):
                        raise HarnessError(f"viewer session renewal failed for tenant {suffix}: HTTP {code}")
                    admissions[suffix] = renewed
                    renewals[suffix] += 1
                    next_renewal = now + 30
                try:
                    code, body = http_bytes(stream_base + admissions[suffix]["playlistUrl"])
                except HarnessError as error:
                    last_media_error = str(error)
                    time.sleep(1)
                    continue
                if code == 401:
                    raise HarnessError(f"authorized playback grant was rejected for tenant {suffix}")
                if code == 200 and body.startswith(b"#EXTM3U"):
                    master_text = body.decode("utf-8", errors="replace")
                    variant = next((line.strip() for line in master_text.splitlines()
                                    if line.strip() and not line.lstrip().startswith("#")
                                    and urllib.parse.urlsplit(line.strip()).path.lower().endswith(".m3u8")), None)
                    if variant and variant.startswith("/broadcast-play/"):
                        try:
                            media_code, media_body = http_bytes(stream_base + variant)
                        except HarnessError as error:
                            last_media_error = str(error)
                            time.sleep(1)
                            continue
                        if media_code == 401:
                            raise HarnessError(f"authorized media-playlist grant was rejected for tenant {suffix}")
                        if media_code == 200 and media_body.startswith(b"#EXTM3U"):
                            media_text = media_body.decode("utf-8", errors="replace")
                            references = [line.strip() for line in media_text.splitlines()
                                          if line.strip() and not line.lstrip().startswith("#")]
                            references.extend(re.findall(r'(?i)URI="([^"]+)"', media_text))
                            segment = next((reference for reference in references
                                            if reference.startswith("/broadcast-play/")
                                            and urllib.parse.urlsplit(reference).path.lower().endswith(
                                                (".ts", ".m4s", ".mp4", ".aac", ".mp3"))), None)
                            if segment:
                                try:
                                    segment_code, segment_body = http_bytes(stream_base + segment)
                                except HarnessError as error:
                                    last_media_error = str(error)
                                    time.sleep(1)
                                    continue
                                if segment_code == 401:
                                    raise HarnessError(f"authorized media-segment grant was rejected for tenant {suffix}")
                                if segment_code == 200 and segment_body:
                                    hls_status[suffix] = code
                                    media_playlist_status[suffix] = media_code
                                    segment_status[suffix] = segment_code
                                    segment_bytes[suffix] = len(segment_body)
                                    break
                time.sleep(1)
            if suffix not in hls_status:
                raise HarnessError("authorized master/media playlist and non-empty segment were not all retrieved "
                                   f"for tenant {suffix}; last master status HTTP {code}; "
                                   f"last transport result {last_media_error or 'HTTP response received'}")

        substituted = (stream_base + f"/broadcast-play/{broadcasts['B']['publicId']}/index.m3u8"
                       + "?token=" + urllib.parse.quote(admissions["A"]["token"], safe=""))
        cross_status, _ = http_bytes(substituted)
        if cross_status != 401:
            raise HarnessError(f"cross-tenant grant substitution was not rejected: HTTP {cross_status}")

        revoke_status, _ = host_http(stream_base + f"/api/playback/{broadcasts['B']['publicId']}/session",
                                     method="DELETE", payload={"credential": credentials["B"]})
        if revoke_status != 204:
            raise HarnessError(f"viewer session revocation failed: HTTP {revoke_status}")
        revoked_status, _ = http_bytes(stream_base + admissions["B"]["playlistUrl"])
        if revoked_status != 401:
            raise HarnessError(f"revoked playback grant remained valid: HTTP {revoked_status}")

        usage: dict[str, int] = {}
        for suffix in ("A", "B"):
            code, result = host_http(stream_base + "/api/broadcasts/viewer-usage", token=users[suffix],
                                     extra_headers={"X-Tenant-ID": fixture["tenants"][suffix]["id"]})
            if code != 200 or not isinstance(result, dict):
                raise HarnessError(f"viewer usage query failed for tenant {suffix}: HTTP {code}")
            usage[suffix] = int(result.get("used", -1))
        if usage["A"] != 1 or usage["B"] != 0:
            raise HarnessError("viewer quota state did not match one active A session and revoked B session")

        legacy_codes: dict[str, str] = {}
        for suffix in ("A", "B"):
            camera = fixture["cameras"][suffix]["id"]
            command = ["docker", "exec", publisher_id, "curl", "--silent", "--output", "/dev/null",
                       "--max-time", "4", "--write-out", "%{http_code}", "--user", f"{urllib.parse.quote(media['STREAMING_MEDIA_READ_USER'], safe='')}:{urllib.parse.quote(media['STREAMING_MEDIA_READ_PASSWORD'], safe='')}",
                       f"http://mediamtx:8888/{camera}/index.m3u8"]
            legacy_codes[suffix] = run(command, timeout=10, check=False).stdout.strip()
            if legacy_codes[suffix] != "404":
                raise HarnessError(f"new OIDC stream unexpectedly appeared at UUID-only alias for tenant {suffix}")

        mediamtx_id = compose(config, "ps", "-q", "mediamtx").stdout.strip()
        inspected = docker_json(["docker", "inspect", mediamtx_id])[0]
        bindings = inspected.get("NetworkSettings", {}).get("Ports", {})
        host_ports = [binding for values in bindings.values() if values for binding in values]
        if host_ports:
            raise HarnessError("MediaMTX has a host port binding")

        media_log = run(["docker", "logs", mediamtx_id], timeout=15, check=False).stdout
        canonical_publishes = {suffix: f"is publishing to path '{fixture['tenants'][suffix]['id']}/{fixture['cameras'][suffix]['id']}'" in media_log
                               for suffix in ("A", "B")}
        if not all(canonical_publishes.values()):
            raise HarnessError("MediaMTX did not record both canonical Camera publish paths")

        publish_role_status: dict[str, str] = {}
        for suffix in ("A", "B"):
            publisher_container = compose(config, "ps", "-q", f"phase34d-media-publisher-{suffix.lower()}").stdout.strip()
            camera_path = f"{fixture['tenants'][suffix]['id']}/{fixture['cameras'][suffix]['id']}"
            probe = run(["docker", "exec", publisher_container, "/bin/sh", "-c",
                         "curl --silent --output /dev/null --max-time 4 --write-out '%{http_code}' "
                         f"--user \"$STREAMING_MEDIA_PUBLISH_USER:$STREAMING_MEDIA_PUBLISH_PASSWORD\" "
                         f"http://mediamtx:8888/{camera_path}/index.m3u8"], timeout=10, check=False)
            publish_role_status[suffix] = probe.stdout.strip()
            if publish_role_status[suffix] != "401":
                raise HarnessError(f"publisher read permission was not denied for tenant {suffix}")

        denied_publish_path = f"{fixture['tenants']['A']['id']}/{uuid.uuid4()}"
        denied_publish_command = (
            "exec ffmpeg -nostdin -hide_banner -loglevel error -f lavfi -i testsrc=size=64x64:rate=1 "
            "-t 2 -an -c:v libx264 -preset ultrafast -f rtsp -rtsp_transport tcp "
            f"\"rtsp://$STREAMING_MEDIA_READ_USER:$STREAMING_MEDIA_READ_PASSWORD@mediamtx:8554/{denied_publish_path}\"")
        denied_publish = run(["docker", "exec",
                              compose(config, "ps", "-q", "phase34d-media-publisher-a").stdout.strip(),
                              "/bin/sh", "-c", denied_publish_command], timeout=15, check=False)
        if denied_publish.returncode == 0 or "401" not in (denied_publish.stdout + denied_publish.stderr):
            raise HarnessError("MediaMTX reader publish permission was not rejected with 401")

        return {"tenant_count": 2,
                "canonical_paths": {suffix: f"{fixture['tenants'][suffix]['id']}/{fixture['cameras'][suffix]['id']}" for suffix in ("A", "B")},
                "canonical_publish_observed": canonical_publishes, "authorized_hls_status": hls_status,
                "authorized_media_playlist_status": media_playlist_status,
                "authorized_segment_status": segment_status, "authorized_segment_bytes": segment_bytes,
                "unauthorized_private_admission_status": unauthorized_private_status,
                "cross_tenant_substitution_status": cross_status, "revoked_grant_status": revoked_status,
                "viewer_session_renewals": renewals,
                "viewer_usage_after_revocation": usage, "legacy_uuid_alias_status": legacy_codes,
                "publisher_read_denial_status": publish_role_status,
                "reader_publish_denial_status": 401,
                "mediamtx_host_bindings": 0, "visibility": {k: broadcasts[k]["visibility"] for k in broadcasts}}

    started = time.monotonic()
    try:
        result = operation()
        append_evidence(config, "MEDIA-D-01", "PASSED",
                        "Two tenants publish canonical RTSP paths and receive only grant-authorized HLS; cross-tenant substitution and revoked grant are rejected",
                        json.dumps(result, sort_keys=True), started,
                        refs=["isolated MediaMTX HLS endpoints", "Broadcast playback HTTP routes",
                              "isolated viewer usage", "MediaMTX container port bindings"],
                        preconditions=["fresh phase34d project", "two persisted tenant-owned Cameras",
                                       "synthetic FFmpeg RTSP sources", "publisher/read ACLs enabled"],
                        details=result)
        print("MEDIA-D-01: PASSED")
        return True
    except Exception as error:
        if isinstance(error, subprocess.TimeoutExpired):
            observed_error = f"{type(error).__name__}: bounded subprocess timed out after {error.timeout}s"
        else:
            observed_error = f"{type(error).__name__}: {error}"
        append_evidence(config, "MEDIA-D-01", "FAILED",
                        "Two-tenant canonical publishing and protected HLS isolation",
                        observed_error, started,
                        refs=["acceptance-evidence/evidence.jsonl"])
        print(f"MEDIA-D-01: FAILED ({type(error).__name__})")
        return False


def cleanup(remove_volumes: bool) -> None:
    config = load_config()
    if not config["project"].startswith(PROJECT_PREFIX + "-"):
        raise HarnessError("refusing cleanup: project name is outside the selected phase34 namespace")
    args = ["down"]
    if remove_volumes:
        args.append("--volumes")
    compose(config, *args, timeout=180)
    print("Dedicated containers/network removed; " + ("dedicated volumes removed" if remove_volumes else "dedicated volumes preserved"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "smoke", "provision", "stop", "kafka-acceptance", "kafka-01",
                 "websocket-fanout", "media-path-acceptance"):
        commands.add_parser(name)
    build_parser = commands.add_parser("build")
    build_parser.add_argument("--optional", action="store_true",
                              help="also build Search and Recording images")
    build_parser.add_argument("--service", action="append",
                              choices=tuple(IMAGE_SUFFIX),
                              help="build or reuse only this selected service image; may be repeated")
    up_parser = commands.add_parser("up")
    up_parser.add_argument("group", choices=("infra", "apps", "optional"))
    cleanup_parser = commands.add_parser("cleanup")
    cleanup_parser.add_argument("--remove-volumes", action="store_true",
                                help="also delete volumes belonging only to this generated phase34c3 project")
    commands.choices["kafka-acceptance"].add_argument("--remaining", action="store_true",
                                help="run KAFKA-02—KAFKA-10 only after KAFKA-01 passed for this project")
    commands.choices["kafka-acceptance"].add_argument("--scenario", action="append",
                                choices=tuple(f"KAFKA-{number:02d}" for number in range(1, 11)),
                                help="retry only a named failed scenario; may be repeated")
    args = parser.parse_args()
    try:
        if args.command == "prepare": prepare()
        elif args.command == "build": build(args.optional, args.service)
        elif args.command == "smoke": return 0 if smoke() else 1
        elif args.command == "kafka-acceptance": return 0 if kafka_acceptance(remaining_only=args.remaining,
                                                        selected_scenarios=args.scenario) else 1
        elif args.command == "kafka-01": return 0 if kafka_acceptance(first_only=True) else 1
        elif args.command == "websocket-fanout": return 0 if websocket_fanout_acceptance() else 1
        elif args.command == "media-path-acceptance": return 0 if media_path_acceptance() else 1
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
