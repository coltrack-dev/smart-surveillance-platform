import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
VALIDATOR_PATH = ROOT / "scripts/validate-backup-offline-images.py"
SPEC = importlib.util.spec_from_file_location("backup_offline_images", VALIDATOR_PATH)
VALIDATOR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VALIDATOR)


class BackupOfflineImagesTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="backup-offline-images-")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.env_path = self.directory / "production.env"
        self.manifest_path = self.directory / "manifest.json"
        self.mapping_path = self.directory / "images.env"
        self.compose_path = self.directory / "compose.json"
        self.output_path = self.directory / "inventory.json"

        self.references = {
            name: f"surveillance/streaming-{name}:v4.2.6-demo.2"
            for name in VALIDATOR.KEYS
        }
        entries = []
        for index, (name, reference) in enumerate(self.references.items(), start=1):
            image_id = f"sha256:{index:064x}"
            entries.append({"name": name, "reference": reference, "tag": reference,
                            "imageId": image_id, "digest": image_id})
        self.manifest_path.write_text(json.dumps({"releaseVersion": "v4.2.6-demo.2", "images": entries}))
        env_lines = [f"{key}={self.references[name]}" for name, key in VALIDATOR.KEYS.items()]
        self.env_path.write_text("\n".join(env_lines) + "\n")
        self.mapping_path.write_text("\n".join(env_lines) + "\n")
        self.compose_path.write_text(json.dumps({"services": {
            "stream-service": {"image": self.references["stream-service"]},
            "postgres": {"image": "postgres:16.13-alpine"},
            "redis": {"image": "redis:8.12.0-alpine3.23"},
        }}))
        self.actual_ids = {entry["reference"]: entry["imageId"] for entry in entries}
        self.actual_ids.update({"postgres:16.13-alpine": "sha256:infra-postgres",
                                "redis:8.12.0-alpine3.23": "sha256:infra-redis"})

    def validate(self, image_ids=None):
        images = self.actual_ids if image_ids is None else image_ids

        def inspect(reference):
            if reference not in images:
                raise subprocess.CalledProcessError(1, ["docker", "image", "inspect", reference])
            return images[reference]

        with mock.patch.object(VALIDATOR, "image_id", side_effect=inspect):
            VALIDATOR.main.__globals__["sys"].argv = [
                str(VALIDATOR_PATH), str(self.env_path), str(self.manifest_path),
                str(self.mapping_path), str(self.compose_path), str(self.output_path),
            ]
            VALIDATOR.main()

    def test_valid_manifest_image_mapping_and_infrastructure_inventory(self):
        self.validate()
        inventory = json.loads(self.output_path.read_text())
        self.assertEqual(inventory["baselineRelease"], "v4.2.6-demo.2")
        self.assertEqual(len(inventory["applicationImages"]), 10)
        self.assertEqual(
            {image["name"]: image["reference"] for image in inventory["applicationImages"]},
            self.references,
        )
        self.assertEqual(inventory["infrastructureImages"], [
            {"service": "postgres", "reference": "postgres:16.13-alpine",
             "imageId": "sha256:infra-postgres"},
            {"service": "redis", "reference": "redis:8.12.0-alpine3.23",
             "imageId": "sha256:infra-redis"},
        ])

    def test_missing_local_image_fails_with_actionable_error(self):
        missing = dict(self.actual_ids)
        missing.pop(self.references["camera-service"])
        with self.assertRaisesRegex(SystemExit, "offline image unavailable: camera-service"):
            self.validate(missing)

    def test_mismatched_docker_image_id_is_rejected(self):
        mismatched = dict(self.actual_ids)
        mismatched[self.references["camera-service"]] = "sha256:" + "f" * 64
        with self.assertRaisesRegex(SystemExit, "offline image identity mismatch: camera-service"):
            self.validate(mismatched)

    def test_offline_mode_keeps_production_tls_and_secret_gates(self):
        script = ROOT / "scripts/backup-streaming-production.sh"
        with tempfile.TemporaryDirectory(prefix="backup-offline-gates-") as tmp:
            directory = Path(tmp)
            env_file = directory / "production.env"
            env_file.write_text("")
            env_file.chmod(0o600)
            base_env = {
                "BACKUP_ENV_FILE": str(env_file),
                "BACKUP_DESTINATION": str(directory),
                "BACKUP_GPG_RECIPIENT": "A" * 40,
                "STREAMING_AGENT_METRICS_TOKEN_FILE": str(directory / "metrics"),
                "STREAMING_MONITORING_OIDC_CLIENT_SECRET_FILE": str(directory / "oidc"),
                "KEYCLOAK_REALM_IMPORT_FILE": str(directory / "realm.json"),
                "BACKUP_OFFLINE_IMAGES": "true",
                "BACKUP_DLT_REPLAY_ENABLED": "false",
                "BACKUP_BASELINE_RELEASE_MANIFEST": str(directory / "manifest.json"),
                "BACKUP_BASELINE_IMAGES_ENV": str(directory / "images.env"),
                "STREAMING_BACKUP_REPO_ROOT": str(ROOT),
            }
            missing_tls = subprocess.run(["bash", str(script), "config"], env=base_env,
                                         text=True, capture_output=True, check=False)
            self.assertNotEqual(missing_tls.returncode, 0)
            self.assertIn("Set the production TLS certificate directory", missing_tls.stderr)

            env_with_tls = {**base_env, "NGINX_TLS_DIRECTORY": str(directory),
                            "STREAMING_NGINX_CONFIG_FILE": str(directory / "nginx.conf")}
            missing_secrets = subprocess.run(["bash", str(script), "config"], env=env_with_tls,
                                             text=True, capture_output=True, check=False)
            self.assertNotEqual(missing_secrets.returncode, 0)
            self.assertIn("production secret validation failed: missing required variables",
                          missing_secrets.stderr)


if __name__ == "__main__":
    unittest.main()
