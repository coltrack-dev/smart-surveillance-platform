import hashlib
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
GENERATOR = ROOT / "scripts/generate-streaming-redis-acl.py"
PREPARE = ROOT / "scripts/prepare-phase426b-customer-env.py"
PREPARE_SPEC = importlib.util.spec_from_file_location("prepare_customer_env", PREPARE)
PREPARE_MODULE = importlib.util.module_from_spec(PREPARE_SPEC)
PREPARE_SPEC.loader.exec_module(PREPARE_MODULE)


class StreamingRedisTelemetryAclTest(unittest.TestCase):
    def test_customer_environment_acl_includes_scoped_telemetry_permissions(self):
        app_password = "synthetic-rate-limit-secret-value-0123456789"
        monitor_password = "synthetic-redis-monitor-secret-value-9876543210"
        acl = PREPARE_MODULE.render_redis_acl(app_password, monitor_password)
        app_hash = hashlib.sha256(app_password.encode()).hexdigest()
        monitor_hash = hashlib.sha256(monitor_password.encode()).hexdigest()
        self.assertIn(f"user default on #{app_hash}", acl)
        self.assertIn("~streaming:playback:rate:v1:*", acl)
        self.assertIn("~streaming:playback:telemetry:v1:*", acl)
        self.assertIn("+hexists +hlen +hgetall +hdel +del", acl)
        self.assertIn(f"user streaming_metrics on #{monitor_hash}", acl)
        self.assertNotIn(app_password, acl)
        self.assertNotIn(monitor_password, acl)

    def test_generated_limiter_acl_scopes_telemetry_hash_commands(self):
        with tempfile.TemporaryDirectory(prefix="redis-telemetry-acl-") as directory:
            root = Path(directory)
            env = root / "synthetic.env"
            env.write_text(
                "PLAYBACK_RATE_LIMIT_REDIS_PASSWORD=synthetic-rate-limit-secret-value-0123456789\n"
                "STREAMING_REDIS_MONITOR_PASSWORD=synthetic-redis-monitor-secret-value-9876543210\n",
                encoding="utf-8",
            )
            env.chmod(0o600)
            acl = root / "redis.acl"
            exporter = root / "exporter.json"
            result = subprocess.run(
                [sys.executable, str(GENERATOR), str(env), str(acl), str(exporter)],
                check=True, capture_output=True, text=True,
            )

            application_hash = hashlib.sha256(
                b"synthetic-rate-limit-secret-value-0123456789").hexdigest()
            line = next(line for line in acl.read_text(encoding="utf-8").splitlines()
                        if line.startswith(f"user default on #{application_hash} "))
            permissions = set(line.split())
            self.assertTrue({
                "~streaming:playback:rate:v1:*", "~streaming:playback:telemetry:v1:*",
                "+eval", "+hset", "+hgetall", "+hdel", "+hlen", "+hexists", "+del",
            }.issubset(permissions))
            self.assertNotIn("synthetic-rate-limit-secret-value-0123456789", acl.read_text())
            self.assertNotIn("synthetic-rate-limit-secret-value-0123456789", result.stdout + result.stderr)
            self.assertEqual(0o444, acl.stat().st_mode & 0o777)
            self.assertEqual(0o444, exporter.stat().st_mode & 0o777)


if __name__ == "__main__":
    unittest.main()
