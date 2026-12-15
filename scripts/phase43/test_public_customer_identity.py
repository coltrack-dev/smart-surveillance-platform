#!/usr/bin/env python3
"""Contract tests for keeping public smoke and customer Agent identities separate."""

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SMOKE_ID = "57bae43a-4974-4914-9b9a-87d99bcb8c6b"
CUSTOMER_ID = "85303205-d54d-471b-8f47-e59b5b718f5a"


def certificate_san_matches(san_output: str, installation_id: str) -> bool:
    expected = f"urn:coltrack:installation:{installation_id}"
    return expected in san_output


class PublicCustomerIdentityTest(unittest.TestCase):
    def test_inventory_separates_customer_route_and_agent_from_smoke(self):
        inventory = (ROOT / "deploy/ansible/inventory/phase43-public-gateway.yml").read_text()
        self.assertIn(f"required_gateway_smoke_installation_uuid: {SMOKE_ID}", inventory)
        self.assertIn(f"required_gateway_customer_installation_uuid: {CUSTOMER_ID}", inventory)
        self.assertIn(f"gateway_browser_route_installation_uuid: {CUSTOMER_ID}", inventory)

    def test_customer_provisioning_uses_identity_specific_protected_paths(self):
        continuation = (ROOT / "deploy/ansible/continue-phase43-public-customer-identity.yml").read_text()
        self.assertIn(f"required_gateway_agent_installation_uuid: \"{{{{ required_gateway_customer_installation_uuid }}}}\"", continuation)
        self.assertIn(f"customer-{CUSTOMER_ID}", continuation)
        self.assertIn(CUSTOMER_ID, continuation.split("required_gateway_smoke_identity_name:", 1)[1].splitlines()[0])

    def test_certificate_san_accepts_only_the_requested_installation(self):
        customer_san = f"X509v3 Subject Alternative Name: URI:urn:coltrack:installation:{CUSTOMER_ID}"
        smoke_san = f"X509v3 Subject Alternative Name: URI:urn:coltrack:installation:{SMOKE_ID}"
        self.assertTrue(certificate_san_matches(customer_san, CUSTOMER_ID))
        self.assertFalse(certificate_san_matches(smoke_san, CUSTOMER_ID))
        self.assertFalse(certificate_san_matches("X509v3 Subject Alternative Name: DNS:agent.example", CUSTOMER_ID))

    def test_customer_san_gate_uses_neutral_resolved_agent_identity(self):
        provisioning = (ROOT / "deploy/ansible/provision-external-gateway-smoke-agent.yml").read_text()
        self.assertIn("gateway_agent_installation_uuid: \"{{ required_gateway_agent_installation_uuid", provisioning)
        self.assertIn("gateway_agent_installation_uuid) in gateway_customer_certificate_san.stdout", provisioning)
        self.assertNotIn("gateway_smoke_installation_uuid", provisioning)


if __name__ == "__main__":
    unittest.main()
