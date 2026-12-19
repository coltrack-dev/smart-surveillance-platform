import importlib.util
import hashlib
import json
import tempfile
import unittest
import sys
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "streaming-release-image-bundle.py"
SPEC = importlib.util.spec_from_file_location("release_bundle", SCRIPT)
bundle = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bundle)


class OfflineInfrastructureBundleTest(unittest.TestCase):
    def test_unified_release_manifest_accepts_all_gateway_component_images(self):
        with tempfile.TemporaryDirectory(prefix="unified-release-bundle-") as temporary:
            release = Path(temporary) / "release-manifest.json"
            image_env = Path(temporary) / "streaming-local-images.env"
            revision = "a" * 40
            records = []
            for index, name in enumerate(sorted(bundle.EXPECTED_IMAGES), start=1):
                repository = f"surveillance/streaming-{name}" if name not in bundle.GATEWAY_IMAGES else f"surveillance/{name}"
                tag = f"{repository}:v4.2.6-demo.1"
                image_id = "sha256:" + f"{index:064x}"
                records.append({"name": name, "tag": tag, "reference": tag, "imageId": image_id,
                                "digest": image_id, "sourceRevision": revision})
            release.write_text(json.dumps({"schemaVersion": 3, "mode": "local", "platform": "linux/amd64",
                                           "releaseVersion": "v4.2.6-demo.1", "sourceRevision": revision,
                                           "playerBuildConfigSha256": hashlib.sha256((
                                               "https://api.example.invalid/api\n"
                                               "https://id.example.invalid/realms/streaming\n"
                                               "https://watch.example.invalid/\n"
                                           ).encode()).hexdigest(),
                                           "images": records}))
            image_env.write_text("EXTERNAL_GATEWAY_IMAGE=surveillance/external-gateway:v4.2.6-demo.1\n"
                                 "GATEWAY_AGENT_IMAGE=surveillance/gateway-agent:v4.2.6-demo.1\n"
                                 "GATEWAY_ADMIN_IMAGE=surveillance/gateway-admin:v4.2.6-demo.1\n")
            image_env.chmod(0o600)
            player_config = Path(temporary) / "player-build-config.env"
            player_config.write_text("STREAMING_PUBLIC_API_URL=https://api.example.invalid/api\n"
                                      "STREAMING_OIDC_ISSUER_URI=https://id.example.invalid/realms/streaming\n"
                                      "STREAMING_OIDC_REDIRECT_URI=https://watch.example.invalid/\n")
            player_config.chmod(0o600)

            _, verified_records = bundle.read_release(release)

            self.assertEqual(len(verified_records), 10)
            self.assertEqual({item["name"] for item in verified_records} & bundle.GATEWAY_IMAGES,
                             bundle.GATEWAY_IMAGES)

            player_config.write_text(player_config.read_text().replace(
                "api.example.invalid", "changed.example.invalid"))
            with self.assertRaisesRegex(ValueError, "does not match the release manifest"):
                bundle.read_release(release)

    def test_load_command_dispatches_bundle_without_release_cli_arguments(self):
        with tempfile.TemporaryDirectory(prefix="offline-image-load-") as temporary:
            with patch.object(sys, "argv", [str(SCRIPT), "load", "--bundle-directory", temporary]), patch.object(
                bundle, "load_bundle"
            ) as load_bundle:
                self.assertEqual(bundle.main(), 0)
            load_bundle.assert_called_once_with(Path(temporary))

    def test_extends_existing_bundle_with_pinned_offline_images_and_compose_aliases(self):
        with tempfile.TemporaryDirectory(prefix="offline-image-bundle-") as temporary:
            root = Path(temporary) / "bundle"
            root.mkdir()
            (root / "images.tar").write_bytes(b"application image archive")
            (root / "source.bundle").write_bytes(b"git source archive")
            bundle.checksum_files(root)
            environment = Path(temporary) / "release.env"
            expected = {}
            rows = []
            for index, (variable, (_, short_name)) in enumerate(bundle.INFRASTRUCTURE_IMAGES.items(), start=1):
                image_id = "sha256:" + f"{index:064x}"
                repository = {
                    "EXTERNAL_EDGE_IMAGE": "nginx",
                    "STREAMING_PRODUCTION_POSTGRES_IMAGE": "postgres",
                    "STREAMING_PRODUCTION_KEYCLOAK_IMAGE": "quay.io/keycloak/keycloak",
                    "STREAMING_PRODUCTION_KAFKA_IMAGE": "apache/kafka",
                    "STREAMING_PRODUCTION_REDIS_IMAGE": "redis",
                    "STREAMING_PRODUCTION_MEDIAMTX_IMAGE": "bluenviron/mediamtx",
                }[variable]
                expected[variable] = (image_id, f"{repository}:accepted", f"{repository}@{image_id}")
                rows.append(f"{variable}={repository}@{image_id}")
            environment.write_text("\n".join(rows) + "\n")

            def fake_run(args, *, capture=True):
                if args[:3] == ["docker", "image", "inspect"]:
                    reference = args[3]
                    variable = next(key for key, (_, _, digest) in expected.items() if digest == reference)
                    image_id, tag, digest = expected[variable]
                    return json.dumps([{"Id": image_id, "RepoTags": [tag], "RepoDigests": [digest]}])
                if args[:3] == ["docker", "image", "save"]:
                    output_index = args.index("--output") + 1
                    Path(args[output_index]).write_bytes(b"synthetic docker archive")
                    return ""
                raise AssertionError(f"unexpected command: {args}")

            with patch.object(bundle, "run", side_effect=fake_run), patch.object(
                bundle, "image_status",
                side_effect=lambda record: next(value[0] for value in expected.values()
                                                if value[1] == record["tag"]),
            ):
                bundle.extend_infrastructure(root, [environment])

            manifest = json.loads((root / "infrastructure-images.json").read_text())
            self.assertEqual(len(manifest["images"]), 6)
            compose = (root / "docker-compose.streaming.offline.yml").read_text()
            self.assertEqual(compose.count("pull_policy: never"), 7)
            self.assertIn("  edge:", compose)
            self.assertIn("keycloak-postgres:", compose)
            self.assertTrue((root / "infrastructure-images.tar").is_file())
            bundle.verify_checksums(root)

    def test_rejects_different_infrastructure_pins_across_releases(self):
        with tempfile.TemporaryDirectory(prefix="offline-image-pins-") as temporary:
            root = Path(temporary)
            bundle_root = root / "bundle"
            bundle_root.mkdir()
            (bundle_root / "images.tar").write_bytes(b"application archive")
            (bundle_root / "source.bundle").write_bytes(b"source history")
            bundle.checksum_files(bundle_root)
            first, second = root / "first.env", root / "second.env"
            rows = [f"{key}=example.invalid/{key.lower()}@sha256:{'a' * 64}"
                    for key in bundle.INFRASTRUCTURE_IMAGES]
            first.write_text("\n".join(rows) + "\n")
            second.write_text("\n".join(rows[:-1] + [rows[-1].replace("a" * 64, "b" * 64)]) + "\n")
            with self.assertRaisesRegex(ValueError, "different infrastructure references"):
                bundle.extend_infrastructure(bundle_root, [first, second])


if __name__ == "__main__":
    unittest.main()
