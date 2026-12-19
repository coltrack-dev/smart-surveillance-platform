import importlib.util
import unittest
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


if __name__ == "__main__":
    unittest.main()
