import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
EXPORTER = ROOT / "deploy/monitoring/imac/docker-container-exporter.py"
SPEC = importlib.util.spec_from_file_location("imac_docker_container_exporter", EXPORTER)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class ImacDockerContainerExporterTest(unittest.TestCase):
    def test_exports_named_container_stats_without_copying_arbitrary_labels(self):
        container_id = "a" * 64
        stats = {
            "cpu_stats": {"cpu_usage": {"total_usage": 3_000_000_000},
                          "system_cpu_usage": 8_000_000_000, "online_cpus": 4},
            "precpu_stats": {"cpu_usage": {"total_usage": 1_000_000_000},
                             "system_cpu_usage": 4_000_000_000},
            "memory_stats": {"usage": 100, "limit": 500, "stats": {"inactive_file": 20}},
            "networks": {"eth0": {"rx_bytes": 11, "tx_bytes": 22}},
            "blkio_stats": {"io_service_bytes_recursive": [
                {"op": "Read", "value": 30}, {"op": "Write", "value": 40}]},
            "pids_stats": {"current": 5},
        }

        def fake_fetch(path):
            if path == "/containers/json?all=0":
                return [{"Id": container_id, "Names": ["/streaming-monitoring-camera-service-1"],
                         "Labels": {"com.docker.compose.project": "phase426b-imac18-2",
                                    "com.docker.compose.service": "camera-service",
                                    "untrusted-label": "must-not-be-exported"}}]
            self.assertEqual(path, f"/containers/{container_id}/stats?stream=false")
            return stats

        with patch.object(MODULE, "fetch", side_effect=fake_fetch):
            lines = MODULE.collect()
        text = "\n".join(lines)
        self.assertIn('streaming_container_cpu_usage_seconds_total{container_id="' + container_id, text)
        self.assertIn('streaming_container_memory_working_set_bytes{', text)
        self.assertIn('streaming_container_network_receive_bytes_total{', text)
        self.assertIn('streaming_container_network_transmit_bytes_total{', text)
        self.assertIn('name="phase426b-imac18-2-camera-service-' + container_id[:12] + '"', text)
        self.assertIn('service="camera-service"', text)
        self.assertIn('streaming_container_cpu_usage_seconds_total{', text)
        self.assertIn("} 3.0", text)
        self.assertNotIn("untrusted-label", text)

    def test_docker_api_failure_is_reported_without_returning_response_body(self):
        with patch.object(MODULE, "fetch", side_effect=OSError("unavailable")):
            lines = MODULE.collect()
        self.assertIn("streaming_docker_api_up 0", lines)

    def test_exposes_only_allowlisted_project_metadata_and_never_arbitrary_labels(self):
        allowed_id = "a" * 64
        unrelated_id = "b" * 64
        stats = {
            "cpu_stats": {"cpu_usage": {"total_usage": 1}, "system_cpu_usage": 1, "online_cpus": 1},
            "memory_stats": {"usage": 64, "limit": 128, "stats": {}},
            "networks": {},
            "blkio_stats": {},
            "pids_stats": {"current": 1},
        }

        def fake_fetch(path):
            if path == "/containers/json?all=0":
                return [
                    {"Id": allowed_id, "Names": ["/phase426b-stream-service-1"], "Labels": {
                        "com.docker.compose.project": "phase426b-imac18-2",
                        "com.docker.compose.service": "stream-service",
                        "example.secret": "must-never-be-exported",
                    }},
                    {"Id": unrelated_id, "Names": ["/private-unrelated-app-1"], "Labels": {
                        "com.docker.compose.project": "unrelated-project",
                        "com.docker.compose.service": "private-service",
                    }},
                ]
            self.assertEqual(path, f"/containers/{allowed_id}/stats?stream=false")
            return stats

        with patch.object(MODULE, "fetch", side_effect=fake_fetch), patch.object(
                MODULE, "ALLOWED_PROJECTS", frozenset({"phase426b-imac18-2", "streaming-monitoring"})):
            rendered = "\n".join(MODULE.collect())
        self.assertIn('name="phase426b-imac18-2-stream-service-aaaaaaaaaaaa"', rendered)
        self.assertIn('service="stream-service"', rendered)
        self.assertNotIn("unrelated-project", rendered)
        self.assertNotIn("private-unrelated-app", rendered)
        self.assertNotIn("must-never-be-exported", rendered)
        self.assertNotIn("example.secret", rendered)


if __name__ == "__main__":
    unittest.main()
