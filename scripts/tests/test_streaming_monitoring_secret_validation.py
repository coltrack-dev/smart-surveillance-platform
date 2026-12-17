import contextlib
import base64
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import importlib.util
from types import SimpleNamespace
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
VALIDATOR = ROOT / "scripts/validate-streaming-production-secrets.py"
VALIDATOR_SPEC = importlib.util.spec_from_file_location("streaming_secret_validator", VALIDATOR)
VALIDATOR_MODULE = importlib.util.module_from_spec(VALIDATOR_SPEC)
VALIDATOR_SPEC.loader.exec_module(VALIDATOR_MODULE)
REQUIRED = {
    "STREAMING_DB_ADMIN_PASSWORD", "STREAMING_IDENTITY_RUNTIME_PASSWORD",
    "STREAMING_IDENTITY_MIGRATOR_PASSWORD", "STREAMING_CAMERA_RUNTIME_PASSWORD",
    "STREAMING_CAMERA_MIGRATOR_PASSWORD", "STREAMING_STREAM_RUNTIME_PASSWORD",
    "STREAMING_STREAM_MIGRATOR_PASSWORD", "STREAMING_WEBSOCKET_RUNTIME_PASSWORD",
    "KEYCLOAK_DB_PASSWORD", "KEYCLOAK_ADMIN_PASSWORD", "PLAYBACK_RATE_LIMIT_REDIS_PASSWORD",
    "VIDEO_INGEST_AGENT_TOKEN", "STREAMING_KAFKA_ADMIN_PASSWORD",
    "STREAMING_KAFKA_CAMERA_SERVICE_PASSWORD", "STREAMING_KAFKA_STREAM_SERVICE_PASSWORD",
    "STREAMING_KAFKA_WEBSOCKET_SERVICE_PASSWORD", "STREAMING_KAFKA_DLT_OPERATOR_PASSWORD",
    "STREAMING_KAFKA_MONITOR_PASSWORD", "STREAMING_POSTGRES_MONITOR_PASSWORD",
    "STREAMING_KEYCLOAK_POSTGRES_MONITOR_PASSWORD", "STREAMING_REDIS_MONITOR_PASSWORD",
    "STREAMING_MEDIA_PUBLISH_PASSWORD", "STREAMING_MEDIA_READ_PASSWORD",
    "BROADCAST_MANAGEMENT_TOKEN", "BROADCAST_PLAYBACK_SECRET",
}
BASE64_KEYS = {"CAMERA_CREDENTIALS_KEY", "STREAMING_INTERNAL_JWT_SECRET",
               "STREAMING_MEDIA_CREDENTIAL_ENCRYPTION_KEY"}
PROTECTED_FILES = {
    "STREAMING_AGENT_METRICS_TOKEN_FILE", "STREAMING_MONITORING_OIDC_CLIENT_SECRET_FILE",
    "STREAMING_PROMETHEUS_HEALTH_PASSWORD_FILE", "STREAMING_POSTGRES_MONITOR_PASSWORD_FILE",
    "STREAMING_KEYCLOAK_POSTGRES_MONITOR_PASSWORD_FILE", "STREAMING_REDIS_MONITOR_PASSWORD_FILE",
    "STREAMING_KAFKA_MONITOR_PASSWORD_FILE",
}
PROTECTED_CONFIG_FILES = {
    "STREAMING_PROMETHEUS_WEB_CONFIG_FILE", "STREAMING_ALERTMANAGER_CONFIG_FILE",
    "STREAMING_REDIS_ACL_FILE", "STREAMING_REDIS_EXPORTER_PASSWORDS_FILE",
}
IMAGE_KEYS = {
    "STREAMING_PRODUCTION_POSTGRES_IMAGE", "STREAMING_PRODUCTION_KEYCLOAK_IMAGE",
    "STREAMING_PRODUCTION_KAFKA_IMAGE", "STREAMING_PRODUCTION_REDIS_IMAGE",
    "STREAMING_PRODUCTION_MEDIAMTX_IMAGE", "STREAMING_PRODUCTION_AGENT_IMAGE",
    "STREAMING_PRODUCTION_CAMERA_IMAGE", "STREAMING_PRODUCTION_GATEWAY_IMAGE",
    "STREAMING_PRODUCTION_IDENTITY_IMAGE", "STREAMING_PRODUCTION_PLAYER_IMAGE",
    "STREAMING_PRODUCTION_STREAM_IMAGE", "STREAMING_PRODUCTION_WEBSOCKET_IMAGE",
}


class StreamingMonitoringSecretValidationTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="streaming-monitoring-validation-")
        self.directory = Path(self.temporary.name)
        self.env = self.directory / "production.env"
        self.values = {}
        self.secrets = {}
        self.configs = {}

        def token(index):
            return ("AbCdEfGhJkLmNpQrStUvWxYz0123456789_-" + f"{index:04d}")

        for index, key in enumerate(sorted(REQUIRED), start=1):
            self.values[key] = token(index)
        file_values = {}
        for index, key in enumerate(sorted(PROTECTED_FILES), start=100):
            secret = token(index)
            if key == "STREAMING_AGENT_METRICS_TOKEN_FILE":
                secret = self.values["VIDEO_INGEST_AGENT_TOKEN"]
            if key == "STREAMING_MONITORING_OIDC_CLIENT_SECRET_FILE":
                secret = token(index + 200)
            matching_env = {
                "STREAMING_POSTGRES_MONITOR_PASSWORD_FILE": "STREAMING_POSTGRES_MONITOR_PASSWORD",
                "STREAMING_KEYCLOAK_POSTGRES_MONITOR_PASSWORD_FILE": "STREAMING_KEYCLOAK_POSTGRES_MONITOR_PASSWORD",
                "STREAMING_REDIS_MONITOR_PASSWORD_FILE": "STREAMING_REDIS_MONITOR_PASSWORD",
                "STREAMING_KAFKA_MONITOR_PASSWORD_FILE": "STREAMING_KAFKA_MONITOR_PASSWORD",
            }.get(key)
            if matching_env:
                secret = self.values[matching_env]
            file_values[key] = secret
        for index, key in enumerate(sorted(BASE64_KEYS), start=1):
            self.values[key] = base64.b64encode(bytes((value + index) % 256 for value in range(32))).decode("ascii")
        for index, key in enumerate(sorted(IMAGE_KEYS), start=1):
            self.values[key] = f"registry.example/streaming/image-{index}@sha256:" + f"{index:064x}"

        for index, (key, value) in enumerate(file_values.items(), start=1):
            target = self.directory / f"secret-{index}"
            target.write_text(value + "\n", encoding="utf-8")
            target.chmod(0o600)
            self.secrets[key] = target
            self.values[key] = str(target)

        redis_password = self.values["PLAYBACK_RATE_LIMIT_REDIS_PASSWORD"]
        metrics_password = self.values["STREAMING_REDIS_MONITOR_PASSWORD"]
        redis_acl = self.directory / "redis.acl"
        redis_acl.write_text(
            f"user default on #{hashlib.sha256(redis_password.encode()).hexdigest()} "
            "~streaming:playback:rate:v1:* ~streaming:playback:telemetry:v1:* "
            "+eval +evalsha +time +hmget +hset +pexpire +ping +hexists +hlen +hgetall +hdel +del\n"
            f"user streaming_metrics on #{hashlib.sha256(metrics_password.encode()).hexdigest()} ~* +ping\n",
            encoding="utf-8")
        self.configs["STREAMING_REDIS_ACL_FILE"] = redis_acl
        exporter = self.directory / "redis-exporter.json"
        exporter.write_text(json.dumps({
            "redis://streaming_metrics@playback-rate-limiter:6379": metrics_password,
        }), encoding="utf-8")
        self.configs["STREAMING_REDIS_EXPORTER_PASSWORDS_FILE"] = exporter
        for index, key in enumerate(PROTECTED_CONFIG_FILES - self.configs.keys(), start=1):
            target = self.directory / f"config-{index}"
            target.write_text("synthetic configuration\n", encoding="utf-8")
            self.configs[key] = target
        for key, target in self.configs.items():
            target.chmod(0o600)
            self.values[key] = str(target)
        # Simulate the compatible private-directory fallback for a synthetic
        # web-auth config; separate tests cover the preferred UID/GID mode.
        self.configs["STREAMING_PROMETHEUS_WEB_CONFIG_FILE"].chmod(0o444)

        self.monitoring_admin = self.directory / "grafana-admin-password"
        self.monitoring_admin.write_text(token(900) + "\n", encoding="utf-8")
        self.monitoring_admin.chmod(0o444)
        self.values["STREAMING_GRAFANA_ADMIN_PASSWORD_FILE"] = str(self.monitoring_admin)
        self.values["STREAMING_PRODUCTION_GRAFANA_IMAGE"] = (
            "grafana/grafana:11.5.2@sha256:" + "a" * 64)
        self.values["STREAMING_PRODUCTION_CADVISOR_IMAGE"] = (
            "gcr.io/cadvisor/cadvisor:v0.49.1@sha256:" + "b" * 64)
        self.values["STREAMING_PRODUCTION_APP_SUBNET"] = "10.254.60.0/24"
        self.values["STREAMING_PRODUCTION_APP_GATEWAY_IP"] = "10.254.60.1"
        self.write_env()

    def tearDown(self):
        self.temporary.cleanup()

    def write_env(self):
        lines = [f"{key}={value}\n" for key, value in sorted(self.values.items())]
        self.env.write_text("".join(lines), encoding="utf-8")
        self.env.chmod(0o600)

    def validate(self, monitoring=False, extra_env=None):
        command = [sys.executable, str(VALIDATOR), str(self.env)]
        if monitoring:
            command.append("--monitoring")
        environment = os.environ.copy()
        environment.update(extra_env or {})
        return subprocess.run(command, check=False, capture_output=True, text=True, env=environment)

    def validate_with_service_group_permissions(self):
        overrides = {
            str(self.secrets["STREAMING_PROMETHEUS_HEALTH_PASSWORD_FILE"]): (65534, 0o440),
            str(self.configs["STREAMING_PROMETHEUS_WEB_CONFIG_FILE"]): (65534, 0o440),
            str(self.monitoring_admin): (472, 0o440),
        }
        original_lstat = Path.lstat

        def synthetic_lstat(path):
            info = original_lstat(path)
            override = overrides.get(str(path))
            if override is None:
                return info
            gid, mode = override
            values = list(info)
            values[0] = stat.S_IFREG | mode
            values[5] = gid
            return os.stat_result(values)

        stdout, stderr = io.StringIO(), io.StringIO()
        code = 0
        with mock.patch.object(Path, "lstat", new=synthetic_lstat), \
                mock.patch.object(sys, "argv", [str(VALIDATOR), str(self.env), "--monitoring"]), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                VALIDATOR_MODULE.main()
            except SystemExit as error:
                code = error.code or 0
        return SimpleNamespace(returncode=code, stdout=stdout.getvalue(), stderr=stderr.getvalue())

    def test_val01_monitoring_disabled_needs_no_grafana_inputs(self):
        self.values.pop("STREAMING_GRAFANA_ADMIN_PASSWORD_FILE")
        self.values.pop("STREAMING_PRODUCTION_GRAFANA_IMAGE")
        self.values.pop("STREAMING_PRODUCTION_CADVISOR_IMAGE")
        self.write_env()
        result = self.validate()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_val02_monitoring_accepts_valid_credentials_and_digest_images(self):
        result = self.validate_with_service_group_permissions()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_monitoring_rejects_gateway_outside_private_app_subnet(self):
        self.values["STREAMING_PRODUCTION_APP_GATEWAY_IP"] = "198.51.100.1"
        self.write_env()
        result = self.validate(monitoring=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("private IPv4 address inside the application subnet", result.stderr)

    def test_val03_missing_grafana_password_file_is_rejected(self):
        self.values["STREAMING_GRAFANA_ADMIN_PASSWORD_FILE"] = str(self.directory / "absent")
        self.write_env()
        result = self.validate(monitoring=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unavailable", result.stderr)

    def test_val04_empty_credential_file_is_rejected(self):
        self.monitoring_admin.chmod(0o600)
        self.monitoring_admin.write_text("", encoding="utf-8")
        self.monitoring_admin.chmod(0o444)
        result = self.validate(monitoring=True)
        self.assertNotEqual(result.returncode, 0)

    def test_val05_dev_null_credential_path_is_rejected(self):
        self.values["STREAMING_GRAFANA_ADMIN_PASSWORD_FILE"] = "/dev/null"
        self.write_env()
        result = self.validate(monitoring=True)
        self.assertNotEqual(result.returncode, 0)

    def test_val06_mutable_grafana_override_is_rejected(self):
        self.values["STREAMING_PRODUCTION_GRAFANA_IMAGE"] = "grafana/grafana:11.5.2"
        self.write_env()
        result = self.validate(monitoring=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("STREAMING_PRODUCTION_GRAFANA_IMAGE", result.stderr)
        self.values["STREAMING_PRODUCTION_GRAFANA_IMAGE"] = (
            "grafana/grafana:11.5.2@sha256:" + "a" * 64)
        self.write_env()
        result = self.validate(monitoring=True, extra_env={
            "STREAMING_PRODUCTION_GRAFANA_IMAGE": "grafana/grafana:latest",
        })
        self.assertNotEqual(result.returncode, 0)

    def test_val07_mutable_cadvisor_override_is_rejected(self):
        self.values["STREAMING_PRODUCTION_CADVISOR_IMAGE"] = "gcr.io/cadvisor/cadvisor:v0.49.1"
        self.write_env()
        result = self.validate(monitoring=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("STREAMING_PRODUCTION_CADVISOR_IMAGE", result.stderr)
        self.values["STREAMING_PRODUCTION_CADVISOR_IMAGE"] = (
            "gcr.io/cadvisor/cadvisor:v0.49.1@sha256:" + "b" * 64)
        self.write_env()
        result = self.validate(monitoring=True, extra_env={
            "STREAMING_PRODUCTION_CADVISOR_IMAGE": "gcr.io/cadvisor/cadvisor:latest",
        })
        self.assertNotEqual(result.returncode, 0)

    def test_val08_public_credential_permissions_are_rejected(self):
        self.monitoring_admin.chmod(0o644)
        result = self.validate(monitoring=True)
        self.assertNotEqual(result.returncode, 0)

    def test_val09_missing_prometheus_datasource_credential_is_rejected(self):
        self.values["STREAMING_PROMETHEUS_HEALTH_PASSWORD_FILE"] = str(self.directory / "missing-prometheus-password")
        self.write_env()
        result = self.validate(monitoring=True)
        self.assertNotEqual(result.returncode, 0)

    def test_val10_existing_validation_remains_compatible_without_monitoring_flag(self):
        self.values.pop("STREAMING_GRAFANA_ADMIN_PASSWORD_FILE")
        self.values.pop("STREAMING_PRODUCTION_GRAFANA_IMAGE")
        self.values.pop("STREAMING_PRODUCTION_CADVISOR_IMAGE")
        self.write_env()
        result = self.validate()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_prometheus_group_read_mode_is_narrow_and_exact(self):
        def info(mode, uid=1000, gid=65534):
            return os.stat_result((stat.S_IFREG | mode, 1, 0, 1, uid, gid, 32, 0, 0, 0))

        self.assertTrue(VALIDATOR_MODULE.is_group_read_only(info(0o440), 65534))
        self.assertFalse(VALIDATOR_MODULE.is_group_read_only(info(0o640), 65534))
        self.assertFalse(VALIDATOR_MODULE.is_group_read_only(info(0o440, gid=1000), 65534))

    def test_grafana_admin_owner_or_group_read_is_restricted(self):
        def info(mode, uid=1000, gid=1000):
            return os.stat_result((stat.S_IFREG | mode, 1, 0, 1, uid, gid, 32, 0, 0, 0))

        self.assertTrue(VALIDATOR_MODULE.is_grafana_owner_only(info(0o400, uid=472)))
        self.assertTrue(VALIDATOR_MODULE.is_grafana_owner_only(info(0o600, uid=472)))
        self.assertTrue(VALIDATOR_MODULE.is_group_read_only(info(0o440, gid=472), 472))
        self.assertFalse(VALIDATOR_MODULE.is_group_read_only(info(0o640, gid=472), 472))


if __name__ == "__main__":
    unittest.main()
