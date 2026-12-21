"""Regression tests for sanitized customer-VM credential evidence files."""
import json
import tempfile
import unittest
from pathlib import Path

import customer_vm_credential_store_test as store_test


class CredentialEvidenceTests(unittest.TestCase):
    def test_atomic_evidence_round_trip_is_one_compact_json_object(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "check-1.json"
            record = {"status": "CREDENTIAL_ACCESS_OBSERVED", "stage": 1, "clean": True}

            store_test.write_evidence_file_atomic(path, record)

            raw = path.read_bytes()
            self.assertNotIn(b"\n", raw)
            self.assertEqual(record, store_test.read_evidence_file(path))

    def test_initial_and_restart_evidence_use_independent_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            first = store_test.evidence_file_path(temporary, 1)
            second = store_test.evidence_file_path(temporary, 2)
            store_test.write_evidence_file_atomic(first, {"stage": 1})
            store_test.write_evidence_file_atomic(second, {"stage": 2})

            self.assertNotEqual(first, second)
            self.assertEqual({"stage": 1}, store_test.read_evidence_file(first))
            self.assertEqual({"stage": 2}, store_test.read_evidence_file(second))

    def test_concatenated_json_objects_are_rejected(self):
        with self.assertRaisesRegex(json.JSONDecodeError, "Extra data"):
            store_test.parse_evidence_bytes(b'{"stage":1}{"stage":2}')

    def test_unloaded_transient_unit_is_clean_but_active_unit_is_not(self):
        self.assertTrue(store_test.unit_state_is_clean({
            "LoadState": "not-found", "ActiveState": "inactive", "SubState": "dead",
        }))
        self.assertTrue(store_test.unit_state_is_clean({
            "LoadState": "loaded", "ActiveState": "inactive", "SubState": "dead",
        }))
        self.assertFalse(store_test.unit_state_is_clean({
            "LoadState": "loaded", "ActiveState": "active", "SubState": "running",
        }))

    def test_generated_service_writer_uses_atomic_per_invocation_files(self):
        source = store_test.unit_child_source("/run/cc-a12-runtime")

        compile(source, "<generated-systemd-unit-check>", "exec")
        self.assertIn('"check-1.json"', source)
        self.assertIn('"check-"+str(record["stage"])+".json"', source)
        self.assertIn("os.replace(temporary,result_path)", source)
        self.assertIn('separators=(",", ":")).encode("utf-8")', source)
        self.assertNotIn("checks.jsonl", source)
        self.assertNotIn('+"\\\\n"', source)


if __name__ == "__main__":
    unittest.main()
