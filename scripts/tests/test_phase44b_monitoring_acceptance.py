import importlib.util
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
HELPER_PATH = ROOT / "scripts/phase44b-monitoring-acceptance.py"
SPEC = importlib.util.spec_from_file_location("phase44b_monitoring_acceptance", HELPER_PATH)
HELPER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(HELPER)


class Phase44BMonitoringAcceptanceTest(unittest.TestCase):
    def test_byte_units_parse_without_shell_or_secret_output(self):
        self.assertEqual(HELPER.byte_value("1.5MiB"), 1.5 * 1024 * 1024)
        self.assertEqual(HELPER.pair_value("2.0MB / 3kB"), (2_000_000, 3_000))
        self.assertIsNone(HELPER.byte_value("unknown"))

    def test_resource_summary_uses_counter_deltas_and_per_service_extrema(self):
        first = {"cpu_percent": 1.0, "memory_bytes": 100, "pids": 2,
                 "network_rx_bytes": 10, "network_tx_bytes": 20,
                 "block_read_bytes": 30, "block_write_bytes": 40}
        second = {"cpu_percent": 3.0, "memory_bytes": 150, "pids": 4,
                  "network_rx_bytes": 50, "network_tx_bytes": 70,
                  "block_read_bytes": 80, "block_write_bytes": 100}
        samples = [{"services": {service: first for service in HELPER.SERVICES}},
                   {"services": {service: second for service in HELPER.SERVICES}}]
        result = HELPER.summarize_resources(samples)
        self.assertEqual(result["prometheus"]["cpu_percent"], {"average": 2.0, "maximum": 3.0})
        self.assertEqual(result["prometheus"]["network_rx_bytes"]["total_delta"], 40)
        self.assertEqual(result["prometheus"]["block_write_bytes"]["total_delta"], 60)

    def test_acceptance_is_hard_bound_to_existing_isolated_project_and_services(self):
        self.assertEqual(HELPER.PROJECT, "phase44b-monitoring-smoke")
        self.assertEqual(set(HELPER.SERVICES), {"prometheus", "grafana", "node-exporter", "cadvisor"})
        compose = HELPER.compose_args()
        self.assertIn("--project-name", compose)
        self.assertIn("--profile", compose)

    def test_diagnostics_distinguish_transport_auth_and_empty_metric_results(self):
        self.assertEqual(HELPER.response_category(-1, {}), "connection_error")
        self.assertEqual(HELPER.response_category(401, {}), "authentication_error")
        self.assertEqual(HELPER.response_category(200, {"data": {"result": []}}), "empty_series")
        self.assertEqual(HELPER.response_category(200, {"data": {"result": [{"metric": {}}]}}), "success")

    def test_private_node_exporter_host_binding_is_gateway_scoped(self):
        services = {"node-exporter": {"network_mode": "host", "web_listen_address": "10.254.60.1:9100"}}
        self.assertTrue(HELPER.private_gateway_bind(services, "10.254.60.1"))
        services["node-exporter"]["web_listen_address"] = "0.0.0.0:9100"
        self.assertFalse(HELPER.private_gateway_bind(services, "10.254.60.1"))


if __name__ == "__main__":
    unittest.main()
