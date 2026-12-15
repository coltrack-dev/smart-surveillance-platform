from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "phase43" / "verify_mtls_probe.py"
spec = importlib.util.spec_from_file_location("verify_mtls_probe", SCRIPT)
assert spec and spec.loader
probe = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = probe
spec.loader.exec_module(probe)


class MtlSProbeValidationTest(unittest.TestCase):
    def test_accepts_openssl_tls13_certificate_required_alert_after_verified_server(self):
        probe.validate_probe_result({
            "rc": 1,
            "stdout": "depth=1 CN=Gateway Test CA\nverify return:1\ndepth=0 CN=gateway.test\nverify return:1",
            "stderr": "error:0A00045C:SSL routines:ssl3_read_bytes:tlsv13 alert certificate required:SSL alert number 116",
        })

    def test_accepts_numeric_certificate_required_alert_diagnostic(self):
        probe.validate_probe_result({
            "rc": 1,
            "stdout": "Verification: OK",
            "stderr": "SSL alert number 116",
        })

    def test_accepts_openssl_message_callback_alert_description(self):
        probe.validate_probe_result({
            "rc": 1,
            "stdout": "Verification: OK",
            "stderr": "<<< TLS 1.3, Alert [length 0002], fatal certificate_required",
        })

    def test_rejects_successful_connection_even_if_transcript_contains_alert_text(self):
        self.assert_rejected({
            "rc": 0,
            "stdout": "verify return:1",
            "stderr": "tlsv13 alert certificate required",
        })

    def test_rejects_connection_refused(self):
        self.assert_rejected({"rc": 1, "stderr": "connect: Connection refused"})

    def test_rejects_timeout(self):
        self.assert_rejected({"rc": 124, "stderr": "Connection timed out"})

    def test_rejects_eof_or_reset(self):
        for diagnostic in ("unexpected eof while reading", "connection reset by peer"):
            with self.subTest(diagnostic=diagnostic):
                self.assert_rejected({"rc": 1, "stderr": diagnostic})

    def test_rejects_untrusted_server_or_hostname_failure(self):
        self.assert_rejected({
            "rc": 1,
            "stdout": "verify return:1",
            "stderr": "certificate verify failed: hostname mismatch; tlsv13 alert certificate required",
        })

    def test_rejects_other_tls_alerts(self):
        self.assert_rejected({
            "rc": 1,
            "stdout": "Verification: OK",
            "stderr": "tlsv13 alert unknown ca: SSL alert number 48",
        })

    def test_rejects_bare_certificate_required_text_without_alert_context(self):
        self.assert_rejected({
            "rc": 1,
            "stdout": "Verification: OK",
            "stderr": "application reported certificate_required",
        })

    def test_rejects_certificate_alert_without_server_verification(self):
        self.assert_rejected({
            "rc": 1,
            "stderr": "tlsv13 alert certificate required: SSL alert number 116",
        })

    def assert_rejected(self, result: dict) -> None:
        with self.assertRaises(probe.ProbeRejected):
            probe.validate_probe_result(result)


if __name__ == "__main__":
    unittest.main()
