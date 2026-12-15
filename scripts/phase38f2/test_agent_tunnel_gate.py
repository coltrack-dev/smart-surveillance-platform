import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location('agent_tunnel_gate', Path(__file__).with_name('agent-tunnel-gate.py'))
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

class AgentTunnelGateTest(unittest.TestCase):
    def evaluate(self, **overrides):
        values = dict(replaced=False, fresh_publication=False, http_status=200,
                      expected_installation='install-a', routed_installation='install-a',
                      response_body=b'<!doctype html><html><head><title>Smart Surveillance Platform</title></head><body><div id="app"></div></body></html>')
        values.update(overrides)
        return gate.evaluate(**values)

    def test_healthy_long_lived_tunnel_needs_no_recent_event(self):
        self.assertEqual('live-request', self.evaluate()['tunnelEvidence'])

    def test_unavailable_tunnel_fails(self):
        with self.assertRaisesRegex(ValueError, 'HTTP 200'):
            self.evaluate(http_status=502)

    def test_incorrect_installation_route_fails(self):
        with self.assertRaisesRegex(ValueError, 'expected installation'):
            self.evaluate(routed_installation='install-b')

    def test_unchanged_same_release_is_live_request_noop(self):
        self.assertTrue(self.evaluate()['accepted'])

    def test_replacement_requires_fresh_publication(self):
        self.assertEqual('fresh-publication', self.evaluate(replaced=True, fresh_publication=True)['tunnelEvidence'])

    def test_replacement_without_publication_fails(self):
        with self.assertRaisesRegex(ValueError, 'fresh authenticated'):
            self.evaluate(replaced=True)

    def test_generic_html_without_real_frontend_marker_fails(self):
        with self.assertRaisesRegex(ValueError, 'frontend markers'):
            self.evaluate(response_body=b'<!doctype html><html><body>generic</body></html>')

if __name__ == '__main__':
    unittest.main()
