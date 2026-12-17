import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DASHBOARD_PATH = ROOT / "deploy/monitoring/grafana/dashboards/infrastructure/streaming-camera-telemetry.json"


class MediaMtxCameraTelemetryDashboardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dashboard = json.loads(DASHBOARD_PATH.read_text(encoding="utf-8"))
        cls.panels = cls.dashboard["panels"]
        cls.expressions = [target["expr"] for panel in cls.panels
                           for target in panel.get("targets", []) if isinstance(target.get("expr"), str)]

    def test_dashboard_is_provisioned_in_an_existing_directory_and_uses_stable_prometheus_uid(self):
        self.assertEqual(self.dashboard["uid"], "streaming-camera-telemetry")
        self.assertEqual(self.dashboard["title"], "Camera Telemetry")
        self.assertTrue(DASHBOARD_PATH.parent.joinpath("streaming-infrastructure.json").is_file())
        self.assertEqual(self.dashboard["time"], {"from": "now-15m", "to": "now"})
        self.assertEqual(self.dashboard["refresh"], "30s")
        self.assertTrue(all(panel.get("datasource", {}).get("uid") == "prometheus"
                            for panel in self.panels if panel.get("type") != "text"))

    def test_camera_selector_shows_only_camera_uuid_not_tenant_path(self):
        variable = self.dashboard["templating"]["list"][0]
        self.assertEqual(variable["name"], "camera_id")
        self.assertIn("paths_bytes_received", variable["query"]["query"])
        regex = variable["regex"].strip("/")
        compiled = re.compile(regex)
        tenant, camera = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        match = compiled.fullmatch(tenant + "/" + camera)
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), camera)
        self.assertEqual(compiled.fullmatch(camera).group(1), camera)
        self.assertNotIn("tenant_id", json.dumps(self.dashboard))

    def test_ingress_egress_use_media_path_counters_and_reset_aware_functions(self):
        expressions = "\n".join(self.expressions)
        self.assertIn("paths_bytes_received", expressions)
        self.assertIn("paths_bytes_sent", expressions)
        self.assertIn("rate(", expressions)
        self.assertIn("increase(", expressions)
        self.assertIn("$__range", expressions)
        self.assertIn("[1d]", expressions)
        self.assertIn("$__rate_interval", expressions)
        self.assertIn('"camera_id"', expressions)
        self.assertNotIn("remoteAddr", expressions)
        self.assertNotIn("rtsp://", expressions)

    def test_reader_support_is_explicitly_unavailable_without_querying_missing_family(self):
        reader_panels = [panel for panel in self.panels if panel.get("title") == "Active readers: unavailable"]
        self.assertEqual(len(reader_panels), 1)
        self.assertIn("does not expose paths_readers", reader_panels[0]["description"])
        self.assertFalse(any("paths_readers" in expression for expression in self.expressions))

    def test_dashboard_distinguishes_mediamtx_counters_from_network_and_billable_traffic(self):
        text = json.dumps(self.dashboard)
        self.assertIn("not customer-billable", text)
        self.assertIn("not physical-interface", text)
        self.assertIn("aggregate path egress", text)
        self.assertTrue(all("camera_id" in panel.get("targets", [{}])[0].get("legendFormat", "")
                            for panel in self.panels if panel.get("type") != "text"))


if __name__ == "__main__":
    unittest.main()
