import importlib.util
import os
import tempfile
import unittest
from pathlib import Path


MODULE_PATH = Path(__file__).with_name("deployment-operation.py")
SPEC = importlib.util.spec_from_file_location("deployment_operation", MODULE_PATH)
operation = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(operation)


class DeploymentOperationTest(unittest.TestCase):
    def setUp(self):
        self.target = {
            "releaseVersion": "v4.2.6-demo.1",
            "sourceRevision": "a" * 40,
            "databaseMigrationInventorySha256": "1" * 64,
            "images": [
                {"name": name, "imageId": "sha256:" + format(index, "x") * 64}
                for index, name in enumerate((
                    "camera-service", "stream-service", "identity-service", "websocket-service",
                    "camera-gateway", "video-ingest-agent", "broadcast-player",
                ), start=1)
            ],
            "thirdPartyImages": [
                {"name": name, "imageId": "sha256:" + format(index, "x") * 64}
                for index, name in enumerate(("postgres", "keycloak", "kafka", "rate-limiter", "mediamtx"), start=8)
            ],
        }
        running = {
            "camera-service": "sha256:" + "1" * 64,
            "stream-service": "sha256:" + "2" * 64,
            "identity-service": "sha256:" + "3" * 64,
            "websocket-service": "sha256:" + "4" * 64,
            "camera-gateway": "sha256:" + "5" * 64,
            "video-ingest-agent": "sha256:" + "6" * 64,
            "broadcast-player": "sha256:" + "7" * 64,
            "streaming-postgres": "sha256:" + "8" * 64,
            "keycloak-postgres": "sha256:" + "8" * 64,
            "keycloak": "sha256:" + "9" * 64,
            "kafka": "sha256:" + "a" * 64,
            "playback-rate-limiter": "sha256:" + "b" * 64,
            "mediamtx": "sha256:" + "c" * 64,
        }
        self.running_raw = "\n".join(
            f"{service}|{image}|hash-{service}|running|healthy" for service, image in running.items()
        )
        self.hashes_raw = "\n".join(f"{service} hash-{service}" for service in running)
        self.status = {
            **self.target,
            "databaseMigrationState": "verified",
            "databaseMigrationStateSnapshot": {"identity": [["6", 123, True]], "camera": [["6", 456, True]], "stream": [["6", 789, True]]},
            "manifestSha256": "3" * 64,
            "deploymentConfigurationSha256": "4" * 64,
            "playbackSmoke": "PASS",
            "knownGood": True,
        }
        self.evidence = {
            "projectPresent": True,
            "status": dict(self.status),
            "target": dict(self.target),
            "pending": False,
            "rollback": False,
            "recover": False,
            "manifestVerified": True,
            "configurationVerified": True,
            "imagesVerified": True,
            "composeVerified": True,
            "targetManifestSha256": "3" * 64,
            "installedManifestSha256": "3" * 64,
            "manifestArtifactsVerified": True,
            "configurationFingerprint": "4" * 64,
            "runtimeContainerInspection": self.running_raw,
            "targetComposeHashesRaw": self.hashes_raw,
            "databaseMigrationStateSnapshot": {"identity": [["6", 123, True]], "camera": [["6", 456, True]], "stream": [["6", 789, True]]},
        }

    def test_verified_same_release_noop_does_not_require_backup(self):
        decision = operation.classify(self.evidence)
        self.assertEqual("verified-same-release-no-op", decision["operation"])
        self.assertFalse(decision["backupRequired"])

    def test_same_release_configuration_drift_requires_backup(self):
        self.evidence["configurationFingerprint"] = "7" * 64
        decision = operation.classify(self.evidence)
        self.assertEqual("same-release-reconfiguration-or-repair", decision["operation"])
        self.assertTrue(decision["backupRequired"])

    def test_same_release_running_image_drift_requires_backup(self):
        self.evidence["runtimeContainerInspection"] = self.running_raw.replace(
            "camera-service|sha256:" + "1" * 64,
            "camera-service|sha256:" + "f" * 64,
        )
        decision = operation.classify(self.evidence)
        self.assertEqual("same-release-reconfiguration-or-repair", decision["operation"])
        self.assertTrue(decision["backupRequired"])

    def test_upgrade_requires_backup(self):
        self.evidence["target"]["releaseVersion"] = "v4.2.6-demo.2"
        decision = operation.classify(self.evidence)
        self.assertEqual("upgrade", decision["operation"])
        self.assertTrue(decision["backupRequired"])

    def test_upgrade_with_changed_migrations_requires_backup(self):
        self.evidence["target"]["releaseVersion"] = "v4.2.6-demo.2"
        self.evidence["target"]["databaseMigrationInventorySha256"] = "2" * 64
        decision = operation.classify(self.evidence)
        self.assertEqual("database-migration", decision["operation"])
        self.assertEqual(["upgrade", "database-migration"], decision["operations"])
        self.assertTrue(decision["backupRequired"])

    def test_same_release_migration_not_verified_requires_backup(self):
        self.evidence["status"].pop("databaseMigrationState")
        decision = operation.classify(self.evidence)
        self.assertEqual("uncertain", decision["operation"])
        self.assertTrue(decision["backupRequired"])

    def test_same_release_migration_inventory_drift_requires_backup(self):
        self.evidence["status"]["databaseMigrationInventorySha256"] = "2" * 64
        decision = operation.classify(self.evidence)
        self.assertEqual("database-migration", decision["operation"])
        self.assertTrue(decision["backupRequired"])

    def test_live_database_migration_drift_requires_backup(self):
        self.evidence["databaseMigrationStateSnapshot"]["camera"] = [["5", 456, True]]
        decision = operation.classify(self.evidence)
        self.assertEqual("database-migration", decision["operation"])
        self.assertTrue(decision["backupRequired"])

    def test_missing_live_database_history_is_uncertain(self):
        self.evidence["databaseMigrationStateSnapshot"]["stream"] = []
        decision = operation.classify(self.evidence)
        self.assertEqual("uncertain", decision["operation"])
        self.assertTrue(decision["backupRequired"])

    def test_uncertain_state_fails_closed(self):
        self.evidence.pop("runtimeContainerInspection")
        decision = operation.classify(self.evidence)
        self.assertEqual("uncertain", decision["operation"])
        self.assertTrue(decision["backupRequired"])

    def test_missing_historical_fingerprints_are_uncertain_not_noop(self):
        self.evidence["status"].pop("manifestSha256")
        decision = operation.classify(self.evidence)
        self.assertEqual("uncertain", decision["operation"])
        self.assertTrue(decision["backupRequired"])

    def test_fresh_install_can_omit_backup_only_without_existing_state(self):
        decision = operation.classify({"projectPresent": False, "status": None, "pending": False})
        self.assertEqual("fresh-install", decision["operation"])
        self.assertFalse(decision["backupRequired"])
        unknown = operation.classify({"projectPresent": False, "status": None})
        self.assertEqual("uncertain", unknown["operation"])
        self.assertTrue(unknown["backupRequired"])

    def test_interrupted_recovery_requires_exact_target_and_backup(self):
        evidence = {
            "projectPresent": True,
            "status": dict(self.status),
            "target": dict(self.target),
            "pending": True,
            "pendingJournal": dict(self.target),
            "recover": True,
        }
        decision = operation.classify(evidence)
        self.assertEqual("interrupted-deployment-recovery", decision["operation"])
        self.assertTrue(decision["backupRequired"])
        evidence["pendingJournal"]["sourceRevision"] = "c" * 40
        self.assertEqual("uncertain", operation.classify(evidence)["operation"])

    def test_interrupted_first_install_recovery_does_not_require_prior_backup(self):
        target = dict(self.target)
        journal = {
            **target,
            "fromRelease": "none",
            "fromSourceRevision": "none",
        }
        decision = operation.classify({
            "projectPresent": True,
            "status": None,
            "target": target,
            "pending": True,
            "pendingJournal": journal,
            "recover": True,
        })
        self.assertEqual("interrupted-first-install-recovery", decision["operation"])
        self.assertFalse(decision["backupRequired"])

    def test_interrupted_first_install_recovery_accepts_partial_target_status(self):
        target = dict(self.target)
        journal = {
            **target,
            "fromRelease": "none",
            "fromSourceRevision": "none",
        }
        decision = operation.classify({
            "projectPresent": True,
            "status": {**target, "knownGood": False, "playbackSmoke": "PENDING"},
            "target": target,
            "pending": True,
            "pendingJournal": journal,
            "recover": True,
        })
        self.assertEqual("interrupted-first-install-recovery", decision["operation"])
        self.assertFalse(decision["backupRequired"])

    def test_interrupted_first_install_retry_without_known_good_prior_release_does_not_require_backup(self):
        target = dict(self.target)
        status = {**target, "knownGood": False, "playbackSmoke": "PENDING"}
        journal = {
            **target,
            "fromRelease": target["releaseVersion"],
            "fromSourceRevision": target["sourceRevision"],
        }
        decision = operation.classify({
            "projectPresent": True,
            "status": status,
            "target": target,
            "pending": True,
            "pendingJournal": journal,
            "recover": True,
        })
        self.assertEqual("interrupted-first-install-recovery", decision["operation"])
        self.assertFalse(decision["backupRequired"])

    def test_rollback_always_requires_backup(self):
        self.evidence["rollback"] = True
        decision = operation.classify(self.evidence)
        self.assertEqual("rollback", decision["operation"])
        self.assertTrue(decision["backupRequired"])

    def test_configuration_fingerprint_tracks_referenced_file_content_and_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            secret = root / "client.secret"
            secret.write_text("private-value", encoding="utf-8")
            os.chmod(secret, 0o600)
            env_file = root / "runtime.env"
            env_file.write_text(f"CLIENT_SECRET_FILE={secret}\n", encoding="utf-8")
            first = operation.configuration_fingerprint([str(env_file)])
            secret.write_text("changed-private-value", encoding="utf-8")
            content_changed = operation.configuration_fingerprint([str(env_file)])
            os.chmod(secret, 0o640)
            mode_changed = operation.configuration_fingerprint([str(env_file)])
        self.assertNotEqual(first, content_changed)
        self.assertNotEqual(content_changed, mode_changed)

    def test_configuration_fingerprint_rejects_unverifiable_relative_file_reference(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / "runtime.env"
            env_file.write_text("CLIENT_SECRET_FILE=relative-secret\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "path is not absolute"):
                operation.configuration_fingerprint([str(env_file)])


if __name__ == "__main__":
    unittest.main()
