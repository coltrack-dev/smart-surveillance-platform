import hashlib
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
GENERATOR = ROOT / "scripts/generate-streaming-redis-acl.py"
TEST_WORK_ROOT = ROOT / "acceptance-evidence/phase46a4-redis-acl-upgrade-20261220/test-work"
TEST_WORK_ROOT.mkdir(parents=True, exist_ok=True)
GENERATOR_SPEC = importlib.util.spec_from_file_location("generate_streaming_redis_acl", GENERATOR)
GENERATOR_MODULE = importlib.util.module_from_spec(GENERATOR_SPEC)
GENERATOR_SPEC.loader.exec_module(GENERATOR_MODULE)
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
        with tempfile.TemporaryDirectory(prefix="redis-telemetry-acl-", dir=TEST_WORK_ROOT) as directory:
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

    def make_existing_acl(self, root, app_password="synthetic-rate-limit-secret-value-0123456789"):
        monitor_password = "synthetic-redis-monitor-secret-value-9876543210"
        acl = root / "redis-users.acl"
        app_hash = hashlib.sha256(app_password.encode()).hexdigest()
        monitor_hash = hashlib.sha256(monitor_password.encode()).hexdigest()
        monitor_line = (
            f"user streaming_metrics on #{monitor_hash} "
            "+ping +info +client|setinfo +client|setname +command|info +config|get\n"
        )
        acl.write_text(
            f"# generated ACL\nuser default on #{app_hash} ~streaming:playback:rate:v1:* "
            "+eval +evalsha +time +hmget +hset +pexpire +ping\n" + monitor_line,
            encoding="utf-8",
        )
        acl.chmod(0o600)
        env = root / "streaming-compose.env"
        env.write_text(
            f"PLAYBACK_RATE_LIMIT_REDIS_PASSWORD={app_password}\n"
            f"STREAMING_REDIS_ACL_FILE={acl}\n",
            encoding="utf-8",
        )
        env.chmod(0o600)
        return acl, env, monitor_line

    def test_upgrade_existing_acl_adds_only_tracker_permissions_to_app_principal(self):
        with tempfile.TemporaryDirectory(prefix="redis-acl-upgrade-", dir=TEST_WORK_ROOT) as directory:
            root = Path(directory)
            acl, env, monitor_line = self.make_existing_acl(root)
            backup = root / "redis-users.acl.pre-upgrade"
            before = acl.read_bytes()
            original_inode = acl.stat().st_ino
            original_mode = acl.stat().st_mode & 0o777
            self.assertTrue(GENERATOR_MODULE.upgrade_existing_acl(env, backup))
            self.assertEqual(before, backup.read_bytes())
            self.assertEqual(0o600, backup.stat().st_mode & 0o777)
            upgraded = acl.read_text(encoding="utf-8")
            default = next(line for line in upgraded.splitlines() if line.startswith("user default "))
            tokens = set(default.split())
            app_hash = "#" + hashlib.sha256(
                b"synthetic-rate-limit-secret-value-0123456789").hexdigest()
            self.assertIn(app_hash, tokens)
            self.assertEqual(
                {"~streaming:playback:rate:v1:*", "~streaming:playback:telemetry:v1:*"},
                {token for token in tokens if token.startswith("~")},
            )
            self.assertEqual(
                {"+eval", "+evalsha", "+time", "+hmget", "+hset", "+pexpire", "+ping",
                 "+hexists", "+hlen", "+hgetall", "+hdel", "+del"},
                {token for token in tokens if token.startswith("+")},
            )
            self.assertEqual(monitor_line, next(
                line for line in upgraded.splitlines(keepends=True)
                if line.startswith("user streaming_metrics ")))
            self.assertEqual(original_inode, acl.stat().st_ino)
            self.assertEqual(original_mode, acl.stat().st_mode & 0o777)
            self.assertFalse(GENERATOR_MODULE.upgrade_existing_acl(env, backup))

    def test_upgrade_existing_acl_rejects_other_namespaces_without_mutation(self):
        with tempfile.TemporaryDirectory(prefix="redis-acl-upgrade-", dir=TEST_WORK_ROOT) as directory:
            root = Path(directory)
            acl, env, _ = self.make_existing_acl(root)
            acl.write_text(acl.read_text().replace(
                "~streaming:playback:rate:v1:*",
                "~streaming:playback:rate:v1:* ~application:private:*"), encoding="utf-8")
            before = acl.read_bytes()
            with self.assertRaisesRegex(ValueError, "unexpected Redis key namespace"):
                GENERATOR_MODULE.upgrade_existing_acl(env, root / "backup")
            self.assertEqual(before, acl.read_bytes())
            self.assertFalse((root / "backup").exists())

    def test_upgrade_existing_acl_rejects_password_mismatch_without_mutation(self):
        with tempfile.TemporaryDirectory(prefix="redis-acl-upgrade-", dir=TEST_WORK_ROOT) as directory:
            root = Path(directory)
            acl, env, _ = self.make_existing_acl(root)
            env.write_text(
                "PLAYBACK_RATE_LIMIT_REDIS_PASSWORD=synthetic-another-rate-limit-password-12345\n"
                f"STREAMING_REDIS_ACL_FILE={acl}\n",
                encoding="utf-8",
            )
            env.chmod(0o600)
            before = acl.read_bytes()
            with self.assertRaisesRegex(ValueError, "hash does not match"):
                GENERATOR_MODULE.upgrade_existing_acl(env, root / "backup")
            self.assertEqual(before, acl.read_bytes())
            self.assertFalse((root / "backup").exists())

    def test_upgrade_existing_acl_cli_uses_documented_backup_then_env_order(self):
        with tempfile.TemporaryDirectory(prefix="redis-acl-upgrade-cli-", dir=TEST_WORK_ROOT) as directory:
            root = Path(directory)
            acl, env, _ = self.make_existing_acl(root)
            backup = root / "redis-users.acl.pre-upgrade"
            result = subprocess.run(
                ["python3", str(GENERATOR), "--upgrade-existing", "--backup", str(backup), str(env)],
                check=True, capture_output=True, text=True,
            )
            self.assertIn("permissions added", result.stdout)
            self.assertTrue(backup.is_file())
            self.assertIn("~streaming:playback:telemetry:v1:*", acl.read_text(encoding="utf-8"))

    def test_upgrade_existing_acl_cli_can_target_container_bound_acl_override(self):
        with tempfile.TemporaryDirectory(prefix="redis-acl-bound-file-", dir=TEST_WORK_ROOT) as directory:
            root = Path(directory)
            configured_acl, env, _ = self.make_existing_acl(root)
            bound_acl = root / "container-bound-redis-users.acl"
            bound_acl.write_bytes(configured_acl.read_bytes())
            backup = root / "redis-users.acl.pre-upgrade"
            result = subprocess.run(
                ["python3", str(GENERATOR), "--upgrade-existing", "--backup", str(backup),
                 "--acl-file", str(bound_acl), str(env)],
                check=True, capture_output=True, text=True,
            )
            self.assertIn("permissions added", result.stdout)
            self.assertIn("~streaming:playback:telemetry:v1:*", bound_acl.read_text(encoding="utf-8"))
            self.assertNotIn("~streaming:playback:telemetry:v1:*", configured_acl.read_text(encoding="utf-8"))

    def test_release_upgrade_refreshes_acl_before_starting_dependencies(self):
        playbook = (ROOT / "deploy/ansible/deploy-streaming.yml").read_text(encoding="utf-8")
        mount = playbook.index("- name: Inspect the ACL file actually mounted by the existing Redis container")
        upgrade = playbook.index("- name: Add only PlaybackDeliveryTracker permissions to the existing Redis app principal")
        probe = playbook.index("- name: Check active Redis telemetry-read permission without creating a key")
        reload = playbook.index("- name: Restart only Redis to load an updated ACL when required")
        dependencies = playbook.index("- name: Start databases, broker, limiter, media and identity dependencies")
        self.assertLess(mount, upgrade)
        self.assertLess(upgrade, probe)
        self.assertLess(probe, reload)
        self.assertLess(reload, dependencies)
        self.assertIn("--upgrade-existing", playbook[upgrade:dependencies])
        self.assertIn("--acl-file", playbook[upgrade:dependencies])
        self.assertIn("['restart', 'playback-rate-limiter']", playbook[reload:dependencies])
        self.assertNotIn("flushall", playbook[upgrade:dependencies].lower())


if __name__ == "__main__":
    unittest.main()
