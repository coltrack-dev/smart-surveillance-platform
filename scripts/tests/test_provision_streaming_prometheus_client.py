import importlib.util
import subprocess
import unittest
from unittest.mock import patch
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "provision-streaming-prometheus-client.py"
SPEC = importlib.util.spec_from_file_location("streaming_prometheus_client", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class StreamingPrometheusClientProvisioningTest(unittest.TestCase):
    def test_client_representation_is_confidential_client_credentials_only(self):
        client = MODULE.client_representation("synthetic-test-secret-value")
        self.assertEqual("streaming-prometheus", client["clientId"])
        self.assertFalse(client["publicClient"])
        self.assertEqual("client-secret", client["clientAuthenticatorType"])
        self.assertTrue(client["serviceAccountsEnabled"])
        self.assertFalse(client["standardFlowEnabled"])
        self.assertFalse(client["implicitFlowEnabled"])
        self.assertFalse(client["directAccessGrantsEnabled"])
        self.assertFalse(client["authorizationServicesEnabled"])
        self.assertEqual(["streaming-api-audience"], client["defaultClientScopes"])
        self.assertEqual([], client["optionalClientScopes"])

    def test_audience_scope_is_the_existing_api_scope(self):
        self.assertEqual("streaming-api-audience", MODULE.REQUIRED_SCOPE)
        self.assertEqual("streaming-api", MODULE.REQUIRED_AUDIENCE)

    @patch.object(MODULE.subprocess, "run")
    def test_target_validation_accepts_only_exact_compose_project(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, stdout="phase426b-imac18-2\n")
        MODULE.validate_target("phase426b-imac18-2", "phase426b-imac18-2-keycloak-1")
        self.assertEqual("phase426b-imac18-2-keycloak-1", run.call_args.args[0][-1])

    @patch.object(MODULE.subprocess, "run")
    def test_target_validation_rejects_mismatched_compose_project(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, stdout="phase44c4d-upg2-20261219\n")
        with self.assertRaisesRegex(RuntimeError, "outside the explicitly selected Compose project"):
            MODULE.validate_target("phase426b-imac18-2", "phase44c4d-upg2-20261219-keycloak-1")

    def test_provision_requires_explicit_target(self):
        with self.assertRaisesRegex(RuntimeError, "explicit Compose project"):
            MODULE.provision(Path("unused"), "", "")


if __name__ == "__main__":
    unittest.main()
