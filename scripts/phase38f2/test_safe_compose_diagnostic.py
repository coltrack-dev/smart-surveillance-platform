from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path


MODULE_PATH = Path(__file__).with_name("safe-compose.py")
SPEC = importlib.util.spec_from_file_location("safe_compose_diagnostic", MODULE_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class SafeComposeDiagnosticTest(unittest.TestCase):
    def test_redacts_env_and_realm_secrets_and_reports_specific_runtime_class(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            env = Path(temporary) / "secrets.env"
            env.write_text("DB_PASSWORD=synthetic-db-password\nMEDIA_TOKEN=fixture-token-value\n")
            realm = Path(temporary) / "realm.json"
            realm.write_text('{"users":[{"credentials":[{"type":"password","value":"realm-password-value"}]}]}')
            secrets = MODULE.secrets_from_file(env) | MODULE.secrets_from_file(realm)

        raw = (
            "failed to create shim task: OCI runtime create failed: "
            "password=synthetic-db-password url=rtsp://viewer:fixture-token-value@media/live "
            "Bearer eyJhbGciOiJub25lIn0.eyJzdWIiOiJ4In0.signature"
        )
        result = MODULE.redact(raw, secrets)
        self.assertEqual(MODULE.classify(result), "containerd-shim-start")
        for secret in ("synthetic-db-password", "fixture-token-value", "realm-password-value"):
            self.assertNotIn(secret, result)
        self.assertNotIn("viewer:", result)
        self.assertNotIn("eyJhbGci", result)

    def test_classifies_storage_failure_without_echoing_raw_diagnostics(self) -> None:
        diagnostic = MODULE.redact("failed: no space left on device password=never-print-this", set())
        self.assertEqual(MODULE.classify(diagnostic), "storage-exhausted")
        self.assertNotIn("never-print-this", diagnostic)


if __name__ == "__main__":
    unittest.main()
