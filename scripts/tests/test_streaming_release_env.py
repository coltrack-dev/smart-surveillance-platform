import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
MERGE = ROOT / "scripts/merge-streaming-release-env.py"
VALIDATE = ROOT / "scripts/validate-streaming-release-manifest.py"
IMAGE_VARIABLES = {
    "camera-service": "STREAMING_PRODUCTION_CAMERA_IMAGE",
    "stream-service": "STREAMING_PRODUCTION_STREAM_IMAGE",
    "identity-service": "STREAMING_PRODUCTION_IDENTITY_IMAGE",
    "websocket-service": "STREAMING_PRODUCTION_WEBSOCKET_IMAGE",
    "camera-gateway": "STREAMING_PRODUCTION_GATEWAY_IMAGE",
    "video-ingest-agent": "STREAMING_PRODUCTION_AGENT_IMAGE",
    "broadcast-player": "STREAMING_PRODUCTION_PLAYER_IMAGE",
}


class StreamingReleaseEnvTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="streaming-release-env-test-")
        self.directory = Path(self.temporary.name)
        self.digest = "sha256:" + "a" * 64
        self.revision = "b" * 40
        self.urls = [
            "https://api.example.invalid/api",
            "https://id.example.invalid/realms/streaming",
            "https://watch.example.invalid/",
        ]
        self.base = self.directory / "base.env"
        self.images = self.directory / "images.env"
        self.merged = self.directory / "merged.env"
        self.manifest = self.directory / "manifest.json"
        base_values = {key: f"ghcr.io/example/old@{self.digest}" for key in IMAGE_VARIABLES.values()}
        base_values.update(dict(zip(("STREAMING_PUBLIC_API_URL", "STREAMING_OIDC_ISSUER_URI",
                                     "STREAMING_OIDC_REDIRECT_URI"), self.urls)))
        self.base.write_text("".join(f"{key}={value}\n" for key, value in base_values.items()))
        self.images.write_text("".join(
            f"{variable}=ghcr.io/example/streaming-{name}@{self.digest}\n"
            for name, variable in IMAGE_VARIABLES.items()))
        self.base.chmod(0o600)
        self.images.chmod(0o600)
        records = []
        for name in IMAGE_VARIABLES:
            image = f"ghcr.io/example/streaming-{name}"
            records.append({
                "name": name,
                "tag": f"{image}:v3.8.0-demo.1",
                "reference": f"{image}@{self.digest}",
                "digest": self.digest,
                "sourceRevision": self.revision,
            })
        fingerprint = hashlib.sha256(("\n".join(self.urls) + "\n").encode()).hexdigest()
        self.payload = {
            "schemaVersion": 1,
            "releaseVersion": "v3.8.0-demo.1",
            "sourceRevision": self.revision,
            "platform": "linux/amd64",
            "playerBuildConfigSha256": fingerprint,
            "images": records,
        }
        self.manifest.write_text(json.dumps(self.payload))
        self.manifest.chmod(0o600)

    def tearDown(self):
        self.temporary.cleanup()

    def run_merge(self, local=False):
        command = [sys.executable, str(MERGE), str(self.base), str(self.images), str(self.merged)]
        if local:
            command.append("--local")
        return subprocess.run(command,
                              check=False, capture_output=True, text=True)

    def run_validate(self, local=False):
        command = [sys.executable, str(VALIDATE), str(self.manifest), str(self.merged)]
        environment = os.environ.copy()
        if local:
            command.append("--local")
            fake_bin = self.directory / "bin"
            fake_bin.mkdir(exist_ok=True)
            fake_docker = fake_bin / "docker"
            fake_docker.write_text("#!/bin/sh\nprintf 'sha256:%s\\n' '" + "a" * 64 + "'\n")
            fake_docker.chmod(0o700)
            environment["PATH"] = f"{fake_bin}:{environment['PATH']}"
        return subprocess.run(command, check=False, capture_output=True, text=True, env=environment)

    def test_merge_overrides_only_application_digests_and_is_private(self):
        result = self.run_merge()
        self.assertEqual(result.returncode, 0, result.stderr)
        values = dict(line.split("=", 1) for line in self.merged.read_text().splitlines())
        self.assertEqual(len(IMAGE_VARIABLES), sum(key in values for key in IMAGE_VARIABLES.values()))
        self.assertTrue(all(values[key].endswith("@" + self.digest) for key in IMAGE_VARIABLES.values()))
        self.assertEqual(values["STREAMING_OIDC_ISSUER_URI"], self.urls[1])
        self.assertEqual(os.stat(self.merged).st_mode & 0o777, 0o600)

    def test_matching_digest_manifest_and_player_fingerprint_validate(self):
        self.assertEqual(self.run_merge().returncode, 0)
        result = self.run_validate()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"applicationImages": 7', result.stdout)

    def test_mismatched_player_fingerprint_is_rejected(self):
        self.assertEqual(self.run_merge().returncode, 0)
        self.payload["playerBuildConfigSha256"] = "0" * 64
        self.manifest.write_text(json.dumps(self.payload))
        result = self.run_validate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("player image OIDC/API configuration", result.stderr)

    def test_local_tag_manifest_and_installed_image_ids_validate(self):
        local_images = {}
        records = []
        image_id = "sha256:" + "a" * 64
        for name, variable in IMAGE_VARIABLES.items():
            reference = f"surveillance/streaming-{name}:v3.8.0-local.1"
            local_images[variable] = reference
            records.append({"name": name, "tag": reference, "reference": reference,
                            "digest": image_id, "imageId": image_id, "sourceRevision": self.revision})
        self.images.write_text("".join(f"{key}={value}\n" for key, value in local_images.items()))
        self.payload.update({"schemaVersion": 2, "mode": "local", "images": records})
        self.manifest.write_text(json.dumps(self.payload))
        self.assertEqual(self.run_merge(local=True).returncode, 0)
        result = self.run_validate(local=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"applicationImages": 7', result.stdout)

    def test_seven_image_names_match_compose_builder_and_validators(self):
        compose = (ROOT / "docker-compose.streaming.production.yml").read_text()
        builder = (ROOT / "scripts/publish-streaming-release.sh").read_text()
        for service, variable in IMAGE_VARIABLES.items():
            self.assertIn(variable, compose)
            self.assertIn(f"build_image {service} ", builder)
        self.assertEqual(len(IMAGE_VARIABLES), 7)


if __name__ == "__main__":
    unittest.main()
