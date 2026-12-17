#!/usr/bin/env python3
"""Validate a production Streaming Compose env file without displaying values."""

import base64
import binascii
import hashlib
import ipaddress
import json
import os
import re
import stat
import sys
from pathlib import Path


REQUIRED = {
    "STREAMING_DB_ADMIN_PASSWORD",
    "STREAMING_IDENTITY_RUNTIME_PASSWORD",
    "STREAMING_IDENTITY_MIGRATOR_PASSWORD",
    "STREAMING_CAMERA_RUNTIME_PASSWORD",
    "STREAMING_CAMERA_MIGRATOR_PASSWORD",
    "STREAMING_STREAM_RUNTIME_PASSWORD",
    "STREAMING_STREAM_MIGRATOR_PASSWORD",
    "STREAMING_WEBSOCKET_RUNTIME_PASSWORD",
    "KEYCLOAK_DB_PASSWORD",
    "KEYCLOAK_ADMIN_PASSWORD",
    "PLAYBACK_RATE_LIMIT_REDIS_PASSWORD",
    "VIDEO_INGEST_AGENT_TOKEN",
    "STREAMING_KAFKA_ADMIN_PASSWORD",
    "STREAMING_KAFKA_CAMERA_SERVICE_PASSWORD",
    "STREAMING_KAFKA_STREAM_SERVICE_PASSWORD",
    "STREAMING_KAFKA_WEBSOCKET_SERVICE_PASSWORD",
    "STREAMING_KAFKA_DLT_OPERATOR_PASSWORD",
    "STREAMING_KAFKA_MONITOR_PASSWORD",
    "STREAMING_POSTGRES_MONITOR_PASSWORD",
    "STREAMING_KEYCLOAK_POSTGRES_MONITOR_PASSWORD",
    "STREAMING_REDIS_MONITOR_PASSWORD",
    "STREAMING_MEDIA_PUBLISH_PASSWORD",
    "STREAMING_MEDIA_READ_PASSWORD",
    "BROADCAST_MANAGEMENT_TOKEN",
    "BROADCAST_PLAYBACK_SECRET",
}
BASE64_KEYS = {
    "CAMERA_CREDENTIALS_KEY",
    "STREAMING_INTERNAL_JWT_SECRET",
    "STREAMING_MEDIA_CREDENTIAL_ENCRYPTION_KEY",
}
PROTECTED_FILES = {
    "STREAMING_AGENT_METRICS_TOKEN_FILE",
    "STREAMING_MONITORING_OIDC_CLIENT_SECRET_FILE",
    "STREAMING_PROMETHEUS_HEALTH_PASSWORD_FILE",
    "STREAMING_POSTGRES_MONITOR_PASSWORD_FILE",
    "STREAMING_KEYCLOAK_POSTGRES_MONITOR_PASSWORD_FILE",
    "STREAMING_REDIS_MONITOR_PASSWORD_FILE",
    "STREAMING_KAFKA_MONITOR_PASSWORD_FILE",
}
PROTECTED_CONFIG_FILES = {
    "STREAMING_PROMETHEUS_WEB_CONFIG_FILE",
    "STREAMING_ALERTMANAGER_CONFIG_FILE",
    "STREAMING_REDIS_ACL_FILE",
    "STREAMING_REDIS_EXPORTER_PASSWORDS_FILE",
}
IMMUTABLE_IMAGE_REFERENCES = {
    "STREAMING_PRODUCTION_POSTGRES_IMAGE",
    "STREAMING_PRODUCTION_KEYCLOAK_IMAGE",
    "STREAMING_PRODUCTION_KAFKA_IMAGE",
    "STREAMING_PRODUCTION_REDIS_IMAGE",
    "STREAMING_PRODUCTION_MEDIAMTX_IMAGE",
    "STREAMING_PRODUCTION_AGENT_IMAGE",
    "STREAMING_PRODUCTION_CAMERA_IMAGE",
    "STREAMING_PRODUCTION_GATEWAY_IMAGE",
    "STREAMING_PRODUCTION_IDENTITY_IMAGE",
    "STREAMING_PRODUCTION_PLAYER_IMAGE",
    "STREAMING_PRODUCTION_STREAM_IMAGE",
    "STREAMING_PRODUCTION_WEBSOCKET_IMAGE",
}
LOCAL_APPLICATION_IMAGE_REFERENCES = {
    "STREAMING_PRODUCTION_AGENT_IMAGE", "STREAMING_PRODUCTION_CAMERA_IMAGE",
    "STREAMING_PRODUCTION_GATEWAY_IMAGE", "STREAMING_PRODUCTION_IDENTITY_IMAGE",
    "STREAMING_PRODUCTION_PLAYER_IMAGE", "STREAMING_PRODUCTION_STREAM_IMAGE",
    "STREAMING_PRODUCTION_WEBSOCKET_IMAGE",
}
MONITORING_IMAGE_REFERENCES = {
    "STREAMING_PRODUCTION_GRAFANA_IMAGE",
    "STREAMING_PRODUCTION_CADVISOR_IMAGE",
}
GRAFANA_CREDENTIAL_FILES = {
    "STREAMING_PROMETHEUS_HEALTH_PASSWORD_FILE",
}
GRAFANA_UID = 472
PROMETHEUS_UID = 65534


def fail(message: str) -> None:
    print(f"production secret validation failed: {message}", file=sys.stderr)
    raise SystemExit(1)


def is_group_read_only(info: os.stat_result, group_uid: int) -> bool:
    return info.st_gid == group_uid and stat.S_IMODE(info.st_mode) == 0o440


def is_grafana_owner_only(info: os.stat_result) -> bool:
    return info.st_uid == GRAFANA_UID and stat.S_IMODE(info.st_mode) in {0o400, 0o600}


def check_private_mount_file(
    key: str,
    path: Path,
    info: os.stat_result,
    *,
    allow_grafana_group: bool = False,
    allow_prometheus_group: bool = False,
) -> None:
    mode = stat.S_IMODE(info.st_mode)
    if mode in {0o400, 0o600}:
        return
    if allow_grafana_group and mode == 0o440 and info.st_gid == GRAFANA_UID:
        return
    if allow_prometheus_group and is_group_read_only(info, PROMETHEUS_UID):
        return
    if mode != 0o444:
        fail(f"{key} must have mode 0400/0600, an approved 0440 service group, or mode 0444 inside a private mode-0700 directory")
    try:
        parent = path.parent.lstat()
    except OSError:
        fail(f"{key} parent directory is unavailable")
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid not in {0, os.getuid()}
            or stat.S_IMODE(parent.st_mode) & 0o077):
        fail(f"{key} mode 0444 requires a root/deployment-owned parent directory with no group/other access")


def main() -> None:
    flags = sys.argv[2:]
    if len(sys.argv) < 2 or len(flags) != len(set(flags)) or not set(flags).issubset({"--local-images", "--monitoring"}):
        fail("usage: validate-streaming-production-secrets.py ENV_FILE [--local-images] [--monitoring]")
    local_images = "--local-images" in flags
    monitoring = "--monitoring" in flags
    path = Path(sys.argv[1])
    try:
        info = path.lstat()
    except OSError:
        fail("environment file is unavailable")
    if not stat.S_ISREG(info.st_mode) or path.is_symlink():
        fail("environment file must be a regular, non-symlink file")
    if info.st_uid not in {0, os.getuid()}:
        fail("environment file must be owned by root or the deployment user")
    if stat.S_IMODE(info.st_mode) & 0o077:
        fail("environment file must not grant group or other access (use mode 0600)")

    values: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        fail("environment file cannot be read as UTF-8")
    for number, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "=" not in line:
            fail(f"invalid environment entry on line {number}")
        key, value = line.split("=", 1)
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", key) or key in values:
            fail(f"invalid or duplicate variable name on line {number}")
        if not value or value != value.strip() or "\n" in value or "\r" in value:
            fail(f"empty or whitespace-padded value for {key}")
        values[key] = value

    if monitoring:
        effective_monitoring_inputs = (
            MONITORING_IMAGE_REFERENCES | GRAFANA_CREDENTIAL_FILES
            | {"STREAMING_GRAFANA_ADMIN_PASSWORD_FILE", "STREAMING_PRODUCTION_APP_SUBNET",
               "STREAMING_PRODUCTION_APP_GATEWAY_IP"}
        )
        for key in effective_monitoring_inputs:
            if key in os.environ:
                override = os.environ[key]
                if not override or override != override.strip() or "\n" in override or "\r" in override:
                    fail(f"invalid environment override for {key}")
                values[key] = override

    monitoring_required = MONITORING_IMAGE_REFERENCES | {
        "STREAMING_GRAFANA_ADMIN_PASSWORD_FILE", "STREAMING_PRODUCTION_APP_SUBNET",
        "STREAMING_PRODUCTION_APP_GATEWAY_IP",
    } if monitoring else set()
    missing = sorted((REQUIRED | BASE64_KEYS | PROTECTED_FILES | PROTECTED_CONFIG_FILES | monitoring_required) - values.keys())
    if missing:
        fail("missing required variables: " + ", ".join(missing))

    if monitoring:
        try:
            app_subnet = ipaddress.ip_network(values["STREAMING_PRODUCTION_APP_SUBNET"], strict=True)
            app_gateway = ipaddress.ip_address(values["STREAMING_PRODUCTION_APP_GATEWAY_IP"])
        except ValueError:
            fail("monitoring application subnet and gateway must be valid IP values")
        if (app_subnet.version != 4 or app_gateway.version != 4 or app_gateway not in app_subnet
                or app_gateway not in app_subnet.hosts() or not app_gateway.is_private):
            fail("monitoring application gateway must be a usable private IPv4 address inside the application subnet")

    for name in IMMUTABLE_IMAGE_REFERENCES | (MONITORING_IMAGE_REFERENCES if monitoring else set()):
        value = values.get(name, "")
        local_reference = (name in LOCAL_APPLICATION_IMAGE_REFERENCES and local_images
                           and re.fullmatch(r"surveillance/streaming-[a-z-]+:v[0-9]+\.[0-9]+\.[0-9]+(?:[.-][A-Za-z0-9_.-]+)?", value))
        if not local_reference and not re.fullmatch(r"[^\s@]+@sha256:[0-9a-f]{64}", value):
            fail(f"{name} must be digest-pinned or a permitted local application tag")

    for key in REQUIRED:
        value = values[key]
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", value):
            fail(f"{key} must be 32–128 URL-safe random characters")
        if len(set(value)) < 12 or any(word in value.lower() for word in
                                       ("password", "default", "synthetic", "example", "local", "secret", "changeme")):
            fail(f"{key} does not meet the production random-value policy")

    protected_file_values: dict[str, str] = {}
    protected_file_info: dict[str, os.stat_result] = {}
    for key in PROTECTED_FILES:
        secret_path = Path(values[key])
        try:
            secret_info = secret_path.lstat()
        except OSError:
            fail(f"{key} target file is unavailable")
        if not stat.S_ISREG(secret_info.st_mode) or secret_path.is_symlink():
            fail(f"{key} must refer to a regular, non-symlink file")
        allowed_owners = {0, os.getuid()}
        if monitoring and key in GRAFANA_CREDENTIAL_FILES:
            allowed_owners.add(GRAFANA_UID)
        if secret_info.st_uid not in allowed_owners:
            fail(f"{key} target must be owned by root or the deployment user")
        check_private_mount_file(
            key,
            secret_path,
            secret_info,
            allow_grafana_group=monitoring and key in GRAFANA_CREDENTIAL_FILES,
            allow_prometheus_group=monitoring and key in GRAFANA_CREDENTIAL_FILES,
        )
        try:
            file_value = secret_path.read_text(encoding="utf-8").removesuffix("\n")
        except (OSError, UnicodeError):
            fail(f"{key} target cannot be read as UTF-8")
        if not file_value or "\n" in file_value or "\r" in file_value or file_value != file_value.strip():
            fail(f"{key} target must contain one non-empty unpadded value")
        protected_file_values[key] = file_value
        protected_file_info[key] = secret_info

    if monitoring:
        admin_path = Path(values["STREAMING_GRAFANA_ADMIN_PASSWORD_FILE"])
        try:
            admin_info = admin_path.lstat()
        except OSError:
            fail("STREAMING_GRAFANA_ADMIN_PASSWORD_FILE target file is unavailable")
        if not stat.S_ISREG(admin_info.st_mode) or admin_path.is_symlink():
            fail("STREAMING_GRAFANA_ADMIN_PASSWORD_FILE must refer to a regular, non-symlink file")
        if admin_info.st_uid not in {0, os.getuid(), GRAFANA_UID}:
            fail("STREAMING_GRAFANA_ADMIN_PASSWORD_FILE target must be owned by root, the deployment user, or Grafana UID 472")
        check_private_mount_file("STREAMING_GRAFANA_ADMIN_PASSWORD_FILE", admin_path, admin_info,
                                 allow_grafana_group=True)
        try:
            admin_password = admin_path.read_text(encoding="utf-8").removesuffix("\n")
        except (OSError, UnicodeError):
            fail("STREAMING_GRAFANA_ADMIN_PASSWORD_FILE target cannot be read as UTF-8")
        if not admin_password or "\n" in admin_password or "\r" in admin_password or admin_password != admin_password.strip():
            fail("STREAMING_GRAFANA_ADMIN_PASSWORD_FILE target must contain one non-empty unpadded value")
        if (not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", admin_password)
                or len(set(admin_password)) < 12
                or any(word in admin_password.lower() for word in
                       ("password", "default", "synthetic", "example", "local", "secret", "changeme"))):
            fail("Grafana admin password must meet the production random-value policy")

        for key in GRAFANA_CREDENTIAL_FILES:
            credential_path = Path(values[key])
            credential_info = protected_file_info[key]
            mode = stat.S_IMODE(credential_info.st_mode)
            readable_by_grafana = (
                (credential_info.st_uid == GRAFANA_UID and bool(mode & stat.S_IRUSR))
                or (credential_info.st_gid == GRAFANA_UID and bool(mode & stat.S_IRGRP))
                # Grafana receives Prometheus' private group as a supplemental group.
                or is_group_read_only(credential_info, PROMETHEUS_UID)
            )
            if not readable_by_grafana:
                fail(f"{key} must be readable by Grafana UID 472 without public access")
            if not is_group_read_only(credential_info, PROMETHEUS_UID):
                fail(f"{key} must use mode 0440 and group GID 65534 for Prometheus and Grafana readers")
        admin_mode = stat.S_IMODE(admin_info.st_mode)
        admin_readable = (
            is_grafana_owner_only(admin_info)
            or is_group_read_only(admin_info, GRAFANA_UID)
        )
        if not admin_readable:
            fail("STREAMING_GRAFANA_ADMIN_PASSWORD_FILE must be readable by Grafana UID 472 without public access")
        if admin_mode not in {0o400, 0o440, 0o600}:
            fail("STREAMING_GRAFANA_ADMIN_PASSWORD_FILE must use owner-only or approved group-only read permissions")
        if admin_mode in {0o400, 0o600} and not is_grafana_owner_only(admin_info):
            fail("owner-only STREAMING_GRAFANA_ADMIN_PASSWORD_FILE requires owner UID 472")
        if admin_mode == 0o440 and admin_info.st_gid != GRAFANA_UID:
            fail("mode 0440 for STREAMING_GRAFANA_ADMIN_PASSWORD_FILE requires group GID 472")

    if protected_file_values["STREAMING_AGENT_METRICS_TOKEN_FILE"] != values["VIDEO_INGEST_AGENT_TOKEN"]:
        fail("Agent metrics token file must match the configured Agent API token")
    prometheus_health_password = protected_file_values["STREAMING_PROMETHEUS_HEALTH_PASSWORD_FILE"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", prometheus_health_password):
        fail("Prometheus health password must be a protected URL-safe secret matching the operator basic-auth password")
    oidc_client_secret = protected_file_values["STREAMING_MONITORING_OIDC_CLIENT_SECRET_FILE"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", oidc_client_secret):
        fail("monitoring OIDC client secret must be 32–128 URL-safe random characters")

    for key, env_name in {
        "STREAMING_POSTGRES_MONITOR_PASSWORD_FILE": "STREAMING_POSTGRES_MONITOR_PASSWORD",
        "STREAMING_KEYCLOAK_POSTGRES_MONITOR_PASSWORD_FILE": "STREAMING_KEYCLOAK_POSTGRES_MONITOR_PASSWORD",
        "STREAMING_REDIS_MONITOR_PASSWORD_FILE": "STREAMING_REDIS_MONITOR_PASSWORD",
        "STREAMING_KAFKA_MONITOR_PASSWORD_FILE": "STREAMING_KAFKA_MONITOR_PASSWORD",
    }.items():
        if protected_file_values[key] != values[env_name]:
            fail(f"{key} must match its configured monitor credential")

    for key in PROTECTED_CONFIG_FILES:
        config_path = Path(values[key])
        try:
            config_info = config_path.lstat()
        except OSError:
            fail(f"{key} target file is unavailable")
        if not stat.S_ISREG(config_info.st_mode) or config_path.is_symlink():
            fail(f"{key} must refer to a regular, non-symlink file")
        if config_info.st_uid not in {0, os.getuid()}:
            fail(f"{key} must be owned by root or the deployment user")
        check_private_mount_file(
            key,
            config_path,
            config_info,
            allow_prometheus_group=monitoring and key == "STREAMING_PROMETHEUS_WEB_CONFIG_FILE",
        )
        if monitoring and key == "STREAMING_PROMETHEUS_WEB_CONFIG_FILE":
            if not is_group_read_only(config_info, PROMETHEUS_UID):
                fail("STREAMING_PROMETHEUS_WEB_CONFIG_FILE must use mode 0440 and group GID 65534 for Prometheus")

    try:
        redis_acl = Path(values["STREAMING_REDIS_ACL_FILE"]).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        fail("Redis ACL file cannot be read")
    for username, secret_name in (
        ("default", "PLAYBACK_RATE_LIMIT_REDIS_PASSWORD"),
        ("streaming_metrics", "STREAMING_REDIS_MONITOR_PASSWORD"),
    ):
        expected_hash = "#" + hashlib.sha256(values[secret_name].encode("utf-8")).hexdigest()
        if not any(line.startswith(f"user {username} on {expected_hash} ") for line in redis_acl.splitlines()):
            fail(f"Redis ACL does not contain the expected hashed {username} account")

    limiter_hash = "#" + hashlib.sha256(values["PLAYBACK_RATE_LIMIT_REDIS_PASSWORD"].encode("utf-8")).hexdigest()
    limiter_acl = next((line for line in redis_acl.splitlines()
                        if line.startswith(f"user default on {limiter_hash} ")), "")
    limiter_permissions = set(limiter_acl.split())
    required_limiter_permissions = {
        "~streaming:playback:rate:v1:*", "+eval", "+evalsha", "+time",
        "+hmget", "+hset", "+pexpire", "+ping",
    }
    if not required_limiter_permissions.issubset(limiter_permissions):
        fail("Redis limiter ACL is missing scoped Lua execution or token-bucket permissions")
    required_telemetry_permissions = {
        "~streaming:playback:telemetry:v1:*", "+hexists", "+hlen", "+hgetall", "+hdel", "+del",
    }
    if not required_telemetry_permissions.issubset(limiter_permissions):
        fail("Redis application ACL is missing scoped playback telemetry state permissions")

    try:
        exporter_passwords = json.loads(Path(values["STREAMING_REDIS_EXPORTER_PASSWORDS_FILE"]).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        fail("Redis exporter password file must be valid protected JSON")
    if exporter_passwords != {"redis://streaming_metrics@playback-rate-limiter:6379": values["STREAMING_REDIS_MONITOR_PASSWORD"]}:
        fail("Redis exporter password file must contain only the configured monitoring endpoint credential")

    required_values = [values[key] for key in REQUIRED] + [oidc_client_secret]
    if monitoring:
        required_values.append(admin_password)
    if len(required_values) != len(set(required_values)):
        fail("required credential values must be unique")

    decoded_keys = []
    for key in BASE64_KEYS:
        try:
            decoded = base64.b64decode(values[key], validate=True)
        except (ValueError, binascii.Error):
            fail(f"{key} must be canonical Base64 for 32 random bytes")
        if (len(decoded) != 32 or len(set(decoded)) < 12
                or base64.b64encode(decoded).decode("ascii") != values[key]):
            fail(f"{key} must be canonical Base64 for 32 random bytes")
        decoded_keys.append(decoded)
    if len(decoded_keys) != len(set(decoded_keys)):
        fail("encryption key values must be unique")

    monitoring_suffix = "; monitoring credentials and immutable images validated" if monitoring else ""
    print(f"production secret validation passed ({len(REQUIRED | BASE64_KEYS) + len(PROTECTED_FILES)} secret inputs and {len(PROTECTED_CONFIG_FILES)} private config files{monitoring_suffix}; values hidden)")


if __name__ == "__main__":
    main()
