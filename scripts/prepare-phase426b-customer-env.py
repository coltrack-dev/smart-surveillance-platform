#!/usr/bin/env python3
"""Create isolated Phase 4.2B customer deployment credentials and Compose inputs."""

import base64
import hashlib
import json
import os
import secrets
import stat
import sys
from pathlib import Path


def render_redis_acl(app_password: str, monitor_password: str) -> str:
    app_hash = hashlib.sha256(app_password.encode()).hexdigest()
    monitor_hash = hashlib.sha256(monitor_password.encode()).hexdigest()
    return (
        f"user default on #{app_hash} ~streaming:playback:rate:v1:* "
        "~streaming:playback:telemetry:v1:* "
        "+eval +evalsha +time +hmget +hset +pexpire +ping +hexists +hlen +hgetall +hdel +del\n"
        f"user streaming_metrics on #{monitor_hash} "
        "+ping +info +client|setinfo +client|setname +command|info +config|get\n"
    )


def write_once(path: Path, data: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode)
    except FileExistsError:
        if not path.is_file() or path.is_symlink() or stat.S_IMODE(path.stat().st_mode) != mode or path.read_text() != data:
            raise ValueError(f"existing protected input differs: {path}")
        return
    with os.fdopen(fd, "w", encoding="utf-8") as target:
        target.write(data)


def main() -> int:
    if len(sys.argv) != 5:
        print("usage: prepare-phase426b-customer-env.py TEMPLATE_ENV OUTPUT_ENV CONFIG_DIR RELEASE_MANIFEST", file=sys.stderr)
        return 2
    template, output, config, manifest_path = map(Path, sys.argv[1:])
    if output.exists():
        if output.is_symlink() or not output.is_file() or stat.S_IMODE(output.stat().st_mode) != 0o600:
            raise ValueError("existing customer environment is not a protected regular file")
        print(f"Preserving existing customer credentials at {output}; explicit rotation is required to replace them")
        return 0
    values = dict(line.split("=", 1) for line in template.read_text().splitlines() if line and not line.startswith("#"))
    required = {
        "STREAMING_DB_ADMIN_PASSWORD", "STREAMING_IDENTITY_RUNTIME_PASSWORD", "STREAMING_IDENTITY_MIGRATOR_PASSWORD",
        "STREAMING_CAMERA_RUNTIME_PASSWORD", "STREAMING_CAMERA_MIGRATOR_PASSWORD", "STREAMING_STREAM_RUNTIME_PASSWORD",
        "STREAMING_STREAM_MIGRATOR_PASSWORD", "STREAMING_WEBSOCKET_RUNTIME_PASSWORD", "KEYCLOAK_DB_PASSWORD",
        "KEYCLOAK_ADMIN_PASSWORD", "PLAYBACK_RATE_LIMIT_REDIS_PASSWORD", "VIDEO_INGEST_AGENT_TOKEN",
        "STREAMING_KAFKA_ADMIN_PASSWORD", "STREAMING_KAFKA_CAMERA_SERVICE_PASSWORD", "STREAMING_KAFKA_STREAM_SERVICE_PASSWORD",
        "STREAMING_KAFKA_WEBSOCKET_SERVICE_PASSWORD", "STREAMING_KAFKA_DLT_OPERATOR_PASSWORD", "STREAMING_KAFKA_MONITOR_PASSWORD",
        "STREAMING_POSTGRES_MONITOR_PASSWORD", "STREAMING_KEYCLOAK_POSTGRES_MONITOR_PASSWORD", "STREAMING_REDIS_MONITOR_PASSWORD",
        "STREAMING_MEDIA_PUBLISH_PASSWORD", "STREAMING_MEDIA_READ_PASSWORD", "BROADCAST_MANAGEMENT_TOKEN", "BROADCAST_PLAYBACK_SECRET",
    }
    for key in required:
        values.setdefault(key, "")
    manifest = json.loads(manifest_path.read_text())
    app_refs = {image["name"]: image["reference"] for image in manifest["images"]}
    app_keys = {
        "STREAMING_PRODUCTION_AGENT_IMAGE": "video-ingest-agent",
        "STREAMING_PRODUCTION_CAMERA_IMAGE": "camera-service",
        "STREAMING_PRODUCTION_GATEWAY_IMAGE": "camera-gateway",
        "STREAMING_PRODUCTION_IDENTITY_IMAGE": "identity-service",
        "STREAMING_PRODUCTION_PLAYER_IMAGE": "broadcast-player",
        "STREAMING_PRODUCTION_STREAM_IMAGE": "stream-service",
        "STREAMING_PRODUCTION_WEBSOCKET_IMAGE": "websocket-service",
    }
    for env_key, image_name in app_keys.items():
        values[env_key] = app_refs[image_name]
    infra_refs = {image["name"]: image["registryDigests"][0] for image in manifest["thirdPartyImages"]}
    for env_key, image_name in {
        "STREAMING_PRODUCTION_POSTGRES_IMAGE": "postgres", "STREAMING_PRODUCTION_KEYCLOAK_IMAGE": "keycloak",
        "STREAMING_PRODUCTION_KAFKA_IMAGE": "kafka", "STREAMING_PRODUCTION_REDIS_IMAGE": "rate-limiter",
        "STREAMING_PRODUCTION_MEDIAMTX_IMAGE": "mediamtx", "EXTERNAL_EDGE_IMAGE": "external-edge",
    }.items():
        values[env_key] = infra_refs[image_name]
    config.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(config, 0o700)
    origin = "https://browser.phase426b.test"
    tenant = "776a1197-d333-4a5a-bcbd-2fb7463b1406"
    for key in values:
        if key.endswith(("PASSWORD", "TOKEN", "SECRET")):
            values[key] = secrets.token_urlsafe(48)
    values["CAMERA_CREDENTIALS_KEY"] = base64.b64encode(secrets.token_bytes(32)).decode()
    values["STREAMING_INTERNAL_JWT_SECRET"] = base64.b64encode(secrets.token_bytes(32)).decode()
    values["STREAMING_MEDIA_CREDENTIAL_ENCRYPTION_KEY"] = base64.b64encode(secrets.token_bytes(32)).decode()
    values.update({
        "STREAMING_OIDC_BASE_URL": origin,
        "STREAMING_OIDC_ISSUER_URI": origin + "/realms/streaming",
        "STREAMING_OIDC_REDIRECT_URI": origin + "/",
        "STREAMING_PUBLIC_API_URL": origin + "/api",
        "STREAMING_PUBLIC_PLAYER_BASE_URL": origin,
        "STREAMING_PUBLIC_PLAYER_ORIGIN": origin,
        "BROADCAST_API_URL": origin + "/api",
        "BROADCAST_PLAYBACK_TTL": "PT10M",
        "BROADCAST_VIEWER_SESSION_TTL": "PT90S",
        "BROADCAST_RATE_LIMIT_PER_MINUTE": "300",
        "BROADCAST_PLAYER_BASE_URL": origin,
        "BROADCAST_PLAYER_ORIGIN": origin,
        "IDENTITY_INVITATIONS_PUBLIC_BASE_URL": origin,
        "KEYCLOAK_ADMIN_USERNAME": "phase426b-admin",
        "KEYCLOAK_REALM_IMPORT_FILE": str(config / "realm-streaming.json"),
        "STREAMING_PRODUCTION_APP_SUBNET": "172.29.64.0/20",
        "STREAMING_PRODUCTION_MEDIA_AUTH_SUBNET": "172.30.250.0/29",
        "STREAMING_PRODUCTION_STREAM_AUTH_IP": "172.30.250.2",
        "STREAMING_PRODUCTION_MEDIAMTX_AUTH_IP": "172.30.250.3",
        "STREAMING_PRODUCTION_MEDIAMTX_AUTH_IP": "172.30.250.3",
        "STREAMING_MEDIA_AUTH_SUBNET": "172.30.250.0/29",
        "STREAMING_MEDIA_AUTH_STREAM_SERVICE_IP": "172.30.250.2",
        "STREAMING_MEDIA_AUTH_MEDIAMTX_IP": "172.30.250.3",
        "STREAMING_TRUSTED_PROXY_CIDRS": "172.29.64.0/20",
        "STREAMING_KEYCLOAK_TRUSTED_PROXY_ADDRESSES": "172.29.64.0/20",
        "STREAMING_GATEWAY_BIND_ADDRESS": "127.0.0.1",
        "STREAMING_GATEWAY_PORT": "28082",
        "STREAMING_KEYCLOAK_BIND_ADDRESS": "127.0.0.1",
        "KEYCLOAK_PORT": "28181",
        "BROADCAST_PLAYER_BIND_ADDRESS": "127.0.0.1",
        "BROADCAST_PLAYER_PORT": "25174",
        "STREAMING_PROMETHEUS_PORT": "29090",
        "EDGE_BIND_ADDRESS": "127.0.0.1",
        "STREAMING_NODE_EXPORTER_TEXTFILE_DIRECTORY": str(config / "node-exporter"),
        "STREAMING_REDIS_ACL_FILE": str(config / "redis-users.acl"),
        "STREAMING_REDIS_EXPORTER_PASSWORDS_FILE": str(config / "redis-exporter.json"),
        "STREAMING_PROMETHEUS_HEALTH_PASSWORD_FILE": str(config / "prometheus-health-password"),
        "STREAMING_MONITORING_OIDC_CLIENT_SECRET_FILE": str(config / "monitoring-oidc-secret"),
        "STREAMING_AGENT_METRICS_TOKEN_FILE": str(config / "agent-metrics-token"),
        "STREAMING_POSTGRES_MONITOR_PASSWORD_FILE": str(config / "postgres-monitor-password"),
        "STREAMING_KEYCLOAK_POSTGRES_MONITOR_PASSWORD_FILE": str(config / "keycloak-postgres-monitor-password"),
        "STREAMING_REDIS_MONITOR_PASSWORD_FILE": str(config / "redis-monitor-password"),
        "STREAMING_KAFKA_MONITOR_PASSWORD_FILE": str(config / "kafka-monitor-password"),
        "STREAMING_PROMETHEUS_WEB_CONFIG_FILE": str(config / "prometheus-web.yml"),
        "STREAMING_ALERTMANAGER_CONFIG_FILE": str(config / "alertmanager.yml"),
        "VIDEO_INGEST_AGENT_ID": "phase426b-video-agent",
        "VIDEO_INGEST_AGENT_LOG_LEVEL": "info",
        "VIDEO_INGEST_AGENT_MAX_CONCURRENT_PROBES": "2",
        "VIDEO_INGEST_AGENT_MAX_PIPELINES": "4",
        "VIDEO_INGEST_AGENT_OUTPUT_HEALTH_INTERVAL_SECONDS": "10",
        "VIDEO_INGEST_AGENT_OUTPUT_READY_TIMEOUT_SECONDS": "30",
        "VIDEO_INGEST_AGENT_OUTPUT_STALL_TIMEOUT_SECONDS": "30",
        "VIDEO_INGEST_AGENT_READY_TIMEOUT_SECONDS": "30",
        "STREAMING_PRODUCTION_MAX_PIPELINES": "4",
        "STREAMING_PRODUCTION_DEFAULT_PLAN": "PRO",
        "STREAMING_MEDIA_AUTH_HTTP_ADDRESS": "http://172.30.250.2:8094/internal/media-auth/authorize",
        "STREAMING_MEDIA_AUTH_HTTP_TIMEOUT": "5s",
        "STREAMING_MEDIA_CREDENTIALS_MODE": "encrypted",
        "STREAMING_MEDIA_AUTH_METHOD": "http",
        "STREAMING_MEDIA_PUBLISH_USER": "phase426b-publisher",
        "STREAMING_MEDIA_READ_USER": "phase426b-reader",
        "IDENTITY_INVITATIONS_DEVELOPMENT_LINK_ENABLED": "false",
        "IDENTITY_QUOTAS_DEFAULT_PLAN": "PRO",
        "STREAM_INGEST_AGENT_SCOPED_PUBLISH_RTSP_BASE_URL": "rtsp://mediamtx:8554",
        "CAMERA_JAVA_OPTS": "-XX:MaxRAMPercentage=70 -XX:+ExitOnOutOfMemoryError",
        "STREAM_JAVA_OPTS": "-XX:MaxRAMPercentage=70 -XX:+ExitOnOutOfMemoryError",
        "IDENTITY_JAVA_OPTS": "-XX:MaxRAMPercentage=70 -XX:+ExitOnOutOfMemoryError",
        "WEBSOCKET_JAVA_OPTS": "-XX:MaxRAMPercentage=70 -XX:+ExitOnOutOfMemoryError",
        "GATEWAY_JAVA_OPTS": "-XX:MaxRAMPercentage=70 -XX:+ExitOnOutOfMemoryError",
        "STREAMING_PRODUCTION_ADMISSION_RPS": "1.0",
        "STREAMING_PRODUCTION_ADMISSION_BURST": "30",
        "STREAMING_PRODUCTION_GRANT_RPS": "1.0",
        "STREAMING_PRODUCTION_GRANT_BURST": "30",
        "STREAMING_PRODUCTION_RELEASE_RPS": "1.0",
        "STREAMING_PRODUCTION_RELEASE_BURST": "30",
        "STREAMING_PRODUCTION_HLS_RPS": "50.0",
        "STREAMING_PRODUCTION_HLS_BURST": "75",
        "STREAMING_PRODUCTION_HLS_CONCURRENCY": "16",
    })
    for name in ("STREAMING_AGENT_METRICS_TOKEN_FILE", "STREAMING_MONITORING_OIDC_CLIENT_SECRET_FILE", "STREAMING_PROMETHEUS_HEALTH_PASSWORD_FILE", "STREAMING_POSTGRES_MONITOR_PASSWORD_FILE", "STREAMING_KEYCLOAK_POSTGRES_MONITOR_PASSWORD_FILE", "STREAMING_REDIS_MONITOR_PASSWORD_FILE", "STREAMING_KAFKA_MONITOR_PASSWORD_FILE"):
        source = {"STREAMING_AGENT_METRICS_TOKEN_FILE": "VIDEO_INGEST_AGENT_TOKEN", "STREAMING_MONITORING_OIDC_CLIENT_SECRET_FILE": None, "STREAMING_PROMETHEUS_HEALTH_PASSWORD_FILE": None, "STREAMING_POSTGRES_MONITOR_PASSWORD_FILE": "STREAMING_POSTGRES_MONITOR_PASSWORD", "STREAMING_KEYCLOAK_POSTGRES_MONITOR_PASSWORD_FILE": "STREAMING_KEYCLOAK_POSTGRES_MONITOR_PASSWORD", "STREAMING_REDIS_MONITOR_PASSWORD_FILE": "STREAMING_REDIS_MONITOR_PASSWORD", "STREAMING_KAFKA_MONITOR_PASSWORD_FILE": "STREAMING_KAFKA_MONITOR_PASSWORD"}[name]
        value = values[source] if source else secrets.token_urlsafe(48)
        if name == "STREAMING_PROMETHEUS_HEALTH_PASSWORD_FILE": value = secrets.token_urlsafe(24)
        write_once(Path(values[name]), value + "\n")
    values["STREAMING_PROMETHEUS_HEALTH_PASSWORD_FILE_VALUE"] = Path(values["STREAMING_PROMETHEUS_HEALTH_PASSWORD_FILE"]).read_text().strip()
    # Redis/config helper files are rendered after the env exists by the maintained release helpers.
    write_once(Path(values["STREAMING_PROMETHEUS_WEB_CONFIG_FILE"]), "basic_auth_users: {}\n")
    write_once(Path(values["STREAMING_ALERTMANAGER_CONFIG_FILE"]), "route:\n  receiver: staging-null\nreceivers:\n  - name: staging-null\n")
    write_once(Path(values["STREAMING_REDIS_ACL_FILE"]), render_redis_acl(
        values["PLAYBACK_RATE_LIMIT_REDIS_PASSWORD"], values["STREAMING_REDIS_MONITOR_PASSWORD"]), 0o444)
    write_once(Path(values["STREAMING_REDIS_EXPORTER_PASSWORDS_FILE"]), json.dumps({"redis://streaming_metrics@playback-rate-limiter:6379": values["STREAMING_REDIS_MONITOR_PASSWORD"]}) + "\n", 0o444)
    realm = json.loads(Path("docker/keycloak/realm-streaming-dev.json").read_text())
    realm["clients"] = [dict(client, redirectUris=[origin + "/"], webOrigins=[origin]) if client.get("clientId") == "streaming-vue" else client for client in realm.get("clients", [])]
    for client in realm["clients"]:
        if client.get("clientId") == "streaming-vue":
            client.setdefault("attributes", {})["pkce.code.challenge.method"] = "S256"
    write_once(config / "realm-streaming.json", json.dumps(realm, indent=2) + "\n")
    runtime = {
        "apiBaseUrl": "/api", "keycloakUrl": origin, "keycloakRealm": "streaming",
        "keycloakClientId": "streaming-vue", "keycloakRedirectUri": origin + "/", "authMode": "oidc",
    }
    write_once(config / "runtime-config.js", "window.__SURVEILLANCE_CONFIG__ = Object.freeze(" + json.dumps(runtime, separators=(",", ":")) + ");\n")
    content = "".join(f"{key}={values[key]}\n" for key in sorted(values) if not key.endswith("_VALUE"))
    write_once(output, content)
    os.chmod(output, 0o600)
    print(f"Prepared isolated customer environment at {output}; tenant={tenant}; issuer={origin}/realms/streaming")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
