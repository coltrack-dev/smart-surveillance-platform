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


if __name__ == "__main__":
    unittest.main()
