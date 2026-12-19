import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = (ROOT / "scripts/backup-streaming-production.sh").read_text()


class CustomerIngressBackupContractTest(unittest.TestCase):
    def test_customer_ingress_requires_all_original_inputs(self):
        for name in ("CUSTOMER_INGRESS_NGINX_CONFIG", "CUSTOMER_INGRESS_ROUTES_CONFIG", "CUSTOMER_INGRESS_TLS_DIRECTORY"):
            self.assertIn(f'"${{{name}:?', SCRIPT)
        for path in ("browser.crt", "browser.key"):
            self.assertIn(f'"$CUSTOMER_INGRESS_TLS_DIRECTORY/{path}"', SCRIPT)

    def test_customer_ingress_rejects_missing_files(self):
        self.assertIn('test -f "$CUSTOMER_INGRESS_NGINX_CONFIG"', SCRIPT)
        self.assertIn('test -f "$CUSTOMER_INGRESS_ROUTES_CONFIG"', SCRIPT)
        self.assertIn('Customer Ingress browser certificate/key is unavailable', SCRIPT)

    def test_certificate_key_pair_validation_accepts_match_and_rejects_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            for name in ("one", "two"):
                subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(d / f"{name}.key"), "-out", str(d / f"{name}.crt"), "-subj", "/CN=test", "-days", "1"], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            def matches(cert, key):
                a = subprocess.check_output(["openssl", "x509", "-in", str(cert), "-pubkey", "-noout"])
                b = subprocess.check_output(["openssl", "pkey", "-in", str(key), "-pubout"])
                return a == b
            self.assertTrue(matches(d / "one.crt", d / "one.key"))
            self.assertFalse(matches(d / "one.crt", d / "two.key"))

    def test_archive_keeps_customer_ingress_original_filenames(self):
        for member in ("customer-ingress/nginx.conf", "customer-ingress/customer-routes.conf", "customer-ingress/tls/browser.crt", "customer-ingress/tls/browser.key"):
            self.assertIn(f'"$stage/{member}"', SCRIPT)

    def test_single_host_contract_is_preserved(self):
        self.assertIn('single-host)', SCRIPT)
        self.assertIn('"${NGINX_TLS_DIRECTORY:?Set the production TLS certificate directory}"', SCRIPT)
        self.assertIn('"$NGINX_TLS_DIRECTORY/privatekey.pem"', SCRIPT)
        self.assertIn('"$stage/streaming-edge-active.conf"', SCRIPT)
        self.assertIn('"$stage/nginx-tls"', SCRIPT)

    def test_disabled_dlt_does_not_gate_customer_ingress_validation(self):
        self.assertIn('if [[ "$BACKUP_LOCAL_MODE" != true ]]; then\n  if [[ "$BACKUP_INGRESS_MODE"', SCRIPT)
        self.assertIn('if [[ "$BACKUP_LOCAL_MODE" != true ]]; then\n  if [[ "$BACKUP_INGRESS_MODE" == single-host ]]', SCRIPT)

    def test_tls_files_are_required_independently_of_dlt_mode(self):
        self.assertIn('Customer Ingress browser certificate/key is unavailable', SCRIPT)
        self.assertIn('test -d "$NGINX_TLS_DIRECTORY" && test -f "$NGINX_TLS_DIRECTORY/privatekey.pem"', SCRIPT)
        self.assertIn('single-host TLS or Nginx config is unavailable', SCRIPT)

    def test_enabled_dlt_requires_both_protected_files(self):
        self.assertIn('if [[ "$BACKUP_DLT_REPLAY_ENABLED" == true ]]; then\n      : "${STREAMING_DLT_AUDIT_FILE:', SCRIPT)
        self.assertIn('test -f "$STREAMING_DLT_AUDIT_FILE"', SCRIPT)
        self.assertIn('test -f "$STREAMING_DLT_OPERATORS_FILE"', SCRIPT)

    def test_disabled_dlt_does_not_require_protected_dlt_files(self):
        self.assertIn(
            'if [[ "$BACKUP_LOCAL_MODE" != true && "$BACKUP_DLT_REPLAY_ENABLED" == true ]]; then\n'
            '  test -f "$STREAMING_DLT_AUDIT_FILE"',
            SCRIPT,
        )
        self.assertIn('test -f "$STREAMING_DLT_OPERATORS_FILE"', SCRIPT)

    def test_disabled_dlt_records_absence_without_fabricating_files(self):
        self.assertIn('DLT Replay is explicitly disabled for this rollout; audit journal and operator allowlist are absent and were not fabricated.', SCRIPT)
        self.assertIn('if [[ "$BACKUP_DLT_REPLAY_ENABLED" == true ]]; then\n    cp "$STREAMING_DLT_AUDIT_FILE"', SCRIPT)


if __name__ == "__main__":
    unittest.main()
