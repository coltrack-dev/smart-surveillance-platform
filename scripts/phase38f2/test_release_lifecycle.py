import importlib.util
import tempfile
import unittest
from pathlib import Path


MODULE_PATH = Path(__file__).with_name("release-lifecycle.py")
SPEC = importlib.util.spec_from_file_location("release_lifecycle", MODULE_PATH)
lifecycle = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lifecycle)


def release(version, revision_char, digest_char):
    return {
        "releaseVersion": version,
        "sourceRevision": revision_char * 40,
        "manifestSha256": digest_char * 64,
        "imageIds": {"app": "sha256:" + digest_char * 64},
    }


class ReleaseLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.previous = release("v1.0.0", "a", "1")
        self.target = release("v1.1.0", "b", "2")
        lifecycle.adopt(self.root, "gateway-agent", self.previous, ["tunnel-published", "HTTP 200 through tunnel"])

    def tearDown(self):
        self.temp.cleanup()

    def start(self):
        return lifecycle.begin(self.root, "gateway-agent", self.target, self.previous)

    def test_successful_transition_atomically_records_status_and_history(self):
        self.assertEqual("STARTED", self.start()["result"])
        lifecycle.advance(self.root, "gateway-agent", "configured")
        lifecycle.advance(self.root, "gateway-agent", "replaced")
        lifecycle.advance(self.root, "gateway-agent", "accepted")
        result = lifecycle.commit(self.root, "gateway-agent", ["tunnel-published", "HTTP 200 through tunnel"])
        self.assertEqual("COMMITTED", result["result"])
        status = lifecycle.read_state(self.root / "gateway-agent/status.json", "test status")
        history = lifecycle.read_state(self.root / "gateway-agent/known-good.json", "test history")
        self.assertEqual(self.target["manifestSha256"], status["manifestSha256"])
        self.assertEqual({"v1.0.0", "v1.1.0"}, {row["releaseVersion"] for row in history["releases"]})
        self.assertFalse((self.root / "gateway-agent/pending.json").exists())

    def test_same_release_is_a_noop(self):
        result = lifecycle.begin(self.root, "gateway-agent", self.previous, self.previous)
        self.assertEqual("NOOP", result["result"])
        self.assertFalse((self.root / "gateway-agent/pending.json").exists())

    def test_manifest_identity_mismatch_is_rejected(self):
        wrong_current = {**self.previous, "manifestSha256": "f" * 64}
        with self.assertRaisesRegex(ValueError, "identity changed"):
            lifecycle.begin(self.root, "gateway-agent", self.target, wrong_current)

    def test_missing_or_malformed_target_image_identity_is_rejected(self):
        invalid_target = {**self.target, "imageIds": {"app": "latest"}}
        with self.assertRaisesRegex(ValueError, "manifest SHA-256"):
            lifecycle.validate_release({**invalid_target, "manifestSha256": "not-a-digest"})

    def test_conflicting_transition_is_blocked_while_pending(self):
        self.start()
        other = release("v1.2.0", "c", "3")
        with self.assertRaisesRegex(ValueError, "another transition is pending"):
            lifecycle.begin(self.root, "gateway-agent", other, self.previous)

    def test_interrupted_transition_requires_exact_recovery_target(self):
        self.start()
        lifecycle.advance(self.root, "gateway-agent", "configured")
        with self.assertRaisesRegex(ValueError, "another transition is pending"):
            lifecycle.begin(self.root, "gateway-agent", release("v1.2.0", "c", "3"), self.previous, recover=True)
        result = lifecycle.begin(self.root, "gateway-agent", self.target, self.previous, recover=True)
        self.assertEqual("RECOVERY", result["result"])

    def test_failed_acceptance_gate_cannot_commit(self):
        self.start()
        lifecycle.advance(self.root, "gateway-agent", "configured")
        lifecycle.advance(self.root, "gateway-agent", "replaced")
        with self.assertRaisesRegex(ValueError, "before replacement and acceptance"):
            lifecycle.commit(self.root, "gateway-agent", ["not yet accepted"])

    def test_recovery_rejects_unsafe_or_mismatched_rollback(self):
        self.start()
        lifecycle.advance(self.root, "gateway-agent", "configured")
        with self.assertRaisesRegex(ValueError, "without proven state compatibility"):
            lifecycle.authorize_recovery(self.root, "gateway-agent", None)
        unsafe = self.rollback_review(stateCompatible=False)
        with self.assertRaisesRegex(ValueError, "without proven state compatibility"):
            lifecycle.authorize_recovery(self.root, "gateway-agent", unsafe)
        wrong = self.rollback_review(fromRelease="v9.9.9")
        with self.assertRaisesRegex(ValueError, "does not bind"):
            lifecycle.authorize_recovery(self.root, "gateway-agent", wrong)

    def rollback_review(self, **overrides):
        review = {
            "fromRelease": self.target["releaseVersion"],
            "fromSourceRevision": self.target["sourceRevision"],
            "fromManifestSha256": self.target["manifestSha256"],
            "toRelease": self.previous["releaseVersion"],
            "toSourceRevision": self.previous["sourceRevision"],
            "toManifestSha256": self.previous["manifestSha256"],
            "stateCompatible": True,
            "reviewedBy": "test-operator",
            "reviewedAt": "2026-12-14T12:00:00Z",
            "evidence": ["isolated transition fixture acceptance"],
        }
        review.update(overrides)
        return review

    def test_recovery_to_compatible_known_good_then_repeated_ack_is_safe(self):
        self.start()
        lifecycle.advance(self.root, "gateway-agent", "configured")
        lifecycle.advance(self.root, "gateway-agent", "replaced")
        authorized = lifecycle.authorize_recovery(self.root, "gateway-agent", self.rollback_review())
        self.assertEqual(self.previous["releaseVersion"], authorized["release"]["releaseVersion"])
        self.assertEqual(self.previous["manifestSha256"], authorized["release"]["manifestSha256"])
        with self.assertRaisesRegex(ValueError, "only a pending or failed"):
            lifecycle.authorize_recovery(self.root, "gateway-agent", self.rollback_review())
        lifecycle.advance(self.root, "gateway-agent", "configured")
        lifecycle.advance(self.root, "gateway-agent", "replaced")
        lifecycle.advance(self.root, "gateway-agent", "accepted")
        lifecycle.recovery_commit(self.root, "gateway-agent", ["tunnel-published", "HTTP 200 through tunnel"])
        with self.assertRaisesRegex(ValueError, "recovery was not explicitly authorized"):
            lifecycle.recovery_commit(self.root, "gateway-agent", ["tunnel-published"])
        self.assertEqual("ACKNOWLEDGED", lifecycle.acknowledge_recovery(self.root, "gateway-agent")["result"])
        with self.assertRaisesRegex(ValueError, "pending journal"):
            lifecycle.acknowledge_recovery(self.root, "gateway-agent")

    def test_component_state_is_independent(self):
        lifecycle.adopt(self.root, "external-gateway", self.previous, ["nginx-ok", "TLS-200"])
        self.start()
        result = lifecycle.begin(self.root, "external-gateway", self.target, self.previous)
        self.assertEqual("STARTED", result["result"])
        self.assertTrue((self.root / "gateway-agent/pending.json").exists())
        self.assertTrue((self.root / "external-gateway/pending.json").exists())


if __name__ == "__main__":
    unittest.main()
