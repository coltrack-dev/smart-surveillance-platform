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
                            for panel in self.panels if panel.get("type") not in ("text", "row")))

    def test_camera_selector_shows_only_camera_uuid_not_tenant_path(self):
        variable = self.dashboard["templating"]["list"][0]
        self.assertEqual(variable["name"], "camera_id")
        self.assertIn("camera_id", variable["query"]["query"])
        self.assertIn("video_ingest_camera", " ".join(self.expressions))
        compiled = re.compile(variable["regex"].strip("/"))
        camera = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        self.assertEqual(compiled.fullmatch(camera).group(0), camera)
        self.assertIsNone(compiled.fullmatch("tenant/" + camera))
        self.assertNotIn("tenant_id", variable["query"]["query"])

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
        self.assertTrue(all("camera_id" in " ".join(t.get("expr", "") for t in panel.get("targets", []))
                            for panel in self.panels if panel.get("type") != "text" and panel.get("title", "").startswith(("Incoming", "Outgoing", "Camera path"))))

    def test_agent_sections_map_only_exported_metrics_and_preserve_no_data_semantics(self):
        panels = {panel["title"]: panel for panel in self.panels}
        expected = {
            "FFmpeg CPU utilization": "video_ingest_camera_process_cpu_utilization_ratio",
            "FFmpeg resident memory": "video_ingest_camera_process_resident_memory_bytes",
            "FFmpeg process uptime": "video_ingest_camera_process_uptime_seconds",
            "FFmpeg process running": "video_ingest_camera_process_running",
            "FFmpeg processing progress": "video_ingest_camera_last_progress_timestamp_seconds",
            "Published output readiness": "video_ingest_camera_published_output_ready",
            "Automatic restart rate": "rate(video_ingest_camera_process_restarts_total",
            "Automatic restarts in range": "increase(video_ingest_camera_process_restarts_total",
            "FFmpeg start failures": "increase(video_ingest_camera_process_failed_starts_total",
            "FFmpeg exit reasons": "video_ingest_camera_process_exits_total",
            "Recovery in progress": "video_ingest_camera_recovery_in_progress",
            "Recovery events": "increase(video_ingest_camera_recovery_successes_total",
            "Recovery duration": "histogram_quantile(0.95",
            "Time since last detected failure": "time() - video_ingest_camera_last_failure_timestamp_seconds",
            "Time since last successful recovery": "time() - video_ingest_camera_last_recovery_timestamp_seconds",
        }
        for title, metric in expected.items():
            panel = panels[title]
            expression = " ".join(target["expr"] for target in panel["targets"])
            self.assertIn(metric, expression, title)
            self.assertIn("camera_id=\"$camera_id\"", expression, title)
            self.assertEqual(panel["fieldConfig"]["defaults"]["noValue"], "No data", title)
        self.assertIn("video_ingest_camera_published_output_ready", panels["Output readiness and recovery timeline"]["targets"][0]["expr"])
        self.assertIn("video_ingest_camera_recovery_in_progress", panels["Output readiness and recovery timeline"]["targets"][1]["expr"])
        self.assertIn("does not prove physical camera packet reception", panels["FFmpeg processing progress"]["description"])

    def test_agent_scrape_uses_bearer_secret_file_on_internal_target(self):
        config = (ROOT / "deploy/monitoring/streaming-production.yml").read_text(encoding="utf-8")
        job = config.split("- job_name: video-ingest-agent", 1)[1].split("- job_name:", 1)[0]
        self.assertIn("metrics_path: /metrics", job)
        self.assertIn("type: Bearer", job)
        self.assertIn("credentials_file: /run/secrets/streaming-agent-metrics-token", job)
        self.assertIn("video-ingest-agent:8098", job)
        self.assertNotIn("ports:", job)

    def test_existing_mediamtx_playback_and_edge_panels_remain(self):
        titles = {panel["title"] for panel in self.panels}
        for title in ("Camera path availability", "Incoming bitrate at MediaMTX",
                      "Outgoing bitrate from MediaMTX", "Authorized playback sessions",
                      "Playback request rate", "Actual edge delivery bitrate",
                      "Edge bytes in selected time range"):
            self.assertIn(title, titles)


if __name__ == "__main__":
    unittest.main()
