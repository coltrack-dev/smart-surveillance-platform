import importlib.util
import json
import hashlib
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess


MODULE_PATH = Path(__file__).with_name("release-transition.py")
SPEC = importlib.util.spec_from_file_location("release_transition", MODULE_PATH)
transition = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(transition)


class ReleaseTransitionTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.current = {
            "releaseVersion": "v1.0.0",
            "sourceRevision": "a" * 40,
        }
        self.target = {
            "releaseVersion": "v1.1.0",
            "sourceRevision": "b" * 40,
        }
        self.old_hash = "1" * 64
        self.new_hash = "2" * 64

    def tearDown(self):
        self.temp.cleanup()

    def review(self, **overrides):
        value = {
            "schemaVersion": 1,
            "fromRelease": self.current["releaseVersion"],
            "fromSourceRevision": self.current["sourceRevision"],
            "fromMigrationInventorySha256": self.old_hash,
            "toRelease": self.target["releaseVersion"],
            "toSourceRevision": self.target["sourceRevision"],
            "toMigrationInventorySha256": self.new_hash,
            "classification": "proven-backward-compatible",
            "forwardCompatible": True,
            "rollbackCompatible": True,
            "reviewedBy": "release-operator",
            "reviewedAt": "2026-12-14T12:00:00Z",
            "evidence": ["reviewed migration SQL and application access patterns"],
        }
        value.update(overrides)
        path = self.root / "migration-review.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def test_identical_migration_inventory_is_no_schema_change(self):
        result = transition.classify_migrations(self.old_hash, self.old_hash, None, self.current, self.target, True)
        self.assertEqual("no-schema-change", result)

    def test_upgrade_order_requires_higher_semver_and_rejects_the_previous_candidate(self):
        transition.validate_release_order("v4.2.6-demo.1", "v4.4.0-demo.1", rollback=False)
        with self.assertRaisesRegex(ValueError, "must be greater"):
            transition.validate_release_order("v4.2.6-demo.1", "v3.8.0-local.8", rollback=False)

    def test_semver_prerelease_order_uses_numeric_identifiers(self):
        self.assertGreater(transition.compare_semver("v4.4.0-demo.10", "v4.4.0-demo.2"), 0)
        self.assertLess(transition.compare_semver("v4.4.0-demo.2", "v4.4.0"), 0)
        self.assertEqual(0, transition.compare_semver("v4.4.0-demo.1", "v4.4.0-demo.1"))

    def test_rollback_may_target_lower_semver_but_still_uses_rollback_flow(self):
        transition.validate_release_order("v4.4.0-demo.1", "v4.2.6-demo.1", rollback=True)

    def test_semver_rejects_leading_zero_core_and_numeric_prerelease(self):
        for value in ("v04.4.0-demo.1", "v4.4.0-demo.01"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "valid SemVer|leading-zero"):
                    transition.parse_semver(value)

    def test_changed_inventory_without_review_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "compatibility review is required"):
            transition.classify_migrations(self.old_hash, self.new_hash, None, self.current, self.target, False)

    def test_review_is_bound_to_exact_release_pair(self):
        review = self.review(fromSourceRevision="c" * 40)
        with self.assertRaisesRegex(ValueError, "does not bind this exact"):
            transition.classify_migrations(self.old_hash, self.new_hash, review, self.current, self.target, False)

    def test_unverified_and_destructive_reviews_are_rejected(self):
        for classification in ("unverified", "incompatible", "destructive"):
            with self.subTest(classification=classification):
                review = self.review(classification=classification)
                with self.assertRaisesRegex(ValueError, "blocked by classification"):
                    transition.classify_migrations(self.old_hash, self.new_hash, review, self.current, self.target, False)

    def test_rollback_requires_separate_rollback_compatibility(self):
        review = self.review(rollbackCompatible=False)
        with self.assertRaisesRegex(ValueError, "not proven compatible"):
            transition.classify_migrations(self.old_hash, self.new_hash, review, self.current, self.target, True)

    def test_image_identity_mismatch_fails_local_preflight(self):
        manifest = {
            "sourceRevision": "a" * 40,
            "images": [{"name": "gateway-agent", "tag": "agent:v1", "imageId": "sha256:" + "a" * 64}],
            "thirdPartyImages": [],
        }
        def runner(*args, **kwargs):
            return CompletedProcess(args[0], 0, json.dumps({"Id": "sha256:" + "b" * 64}), "")
        with self.assertRaisesRegex(ValueError, "missing or mismatched: gateway-agent"):
            transition.inspect_local_images(manifest, "gateway-agent", runner)

    def test_release_artifact_checksums_accept_player_build_config(self):
        release = self.root / "release"
        release.mkdir()
        artifacts = {
            "release-manifest.json": json.dumps({
                "releaseVersion": "v4.4.0-demo.1",
                "sourceRevision": "c" * 40,
                "databaseMigrationInventorySha256": self.old_hash,
                "images": [{"name": "camera", "tag": "camera:v4.4.0-demo.1",
                            "imageId": "sha256:" + "a" * 64}],
                "thirdPartyImages": [],
            }),
            "streaming-local-images.env": "STREAMING_CAMERA_IMAGE=camera:v4.4.0-demo.1\n",
            "player-build-config.env": "STREAMING_PUBLIC_API_URL=https://example.invalid/api\n",
        }
        for name, content in artifacts.items():
            (release / name).write_text(content, encoding="utf-8")
        sums = "".join(
            f"{hashlib.sha256(content.encode('utf-8')).hexdigest()}  {name}\n"
            for name, content in artifacts.items()
        )
        (release / "SHA256SUMS").write_text(sums, encoding="utf-8")

        result = transition.verify_release_artifacts(release / "release-manifest.json")
        self.assertEqual("v4.4.0-demo.1", result["releaseVersion"])

        (release / "player-build-config.env").write_text("tampered\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "checksum mismatch: player-build-config.env"):
            transition.verify_release_artifacts(release / "release-manifest.json")

    def test_changed_gateway_agent_pair_requires_contract(self):
        with self.assertRaisesRegex(ValueError, "accepted exact-pair"):
            transition.validate_peer_compatibility(None, "gateway-agent", {"gateway": "v1", "agent": "v1"}, {"gateway": "v2", "agent": "v2"})

    def test_exact_gateway_agent_pair_contract_passes(self):
        contract = self.root / "pairs.json"
        contract.write_text(json.dumps({"acceptedPairs": [{"gateway": "v2", "agent": "v2"}], "evidence": ["acceptance-report.md"]}), encoding="utf-8")
        transition.validate_peer_compatibility(contract, "gateway-agent", {"gateway": "v1", "agent": "v1"}, {"gateway": "v2", "agent": "v2"})

    def test_rollback_requires_state_compatibility_review_even_without_schema_change(self):
        with self.assertRaisesRegex(ValueError, "application/state compatibility review"):
            transition.validate_rollback_review(None, self.current, self.target)
        review = self.root / "rollback-review.json"
        review.write_text(json.dumps({
            "schemaVersion": 1,
            "fromRelease": self.current["releaseVersion"],
            "fromSourceRevision": self.current["sourceRevision"],
            "toRelease": self.target["releaseVersion"],
            "toSourceRevision": self.target["sourceRevision"],
            "stateCompatible": True,
            "reviewedBy": "release-operator",
            "reviewedAt": "2026-12-14T12:00:00Z",
            "evidence": ["reviewed write-path compatibility and persisted state semantics"],
        }), encoding="utf-8")
        transition.validate_rollback_review(review, self.current, self.target)


if __name__ == "__main__":
    unittest.main()
