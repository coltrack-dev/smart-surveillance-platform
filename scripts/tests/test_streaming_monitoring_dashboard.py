import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DASHBOARD = ROOT / "deploy/monitoring/grafana/dashboards/infrastructure/streaming-infrastructure.json"
OVERVIEW = ROOT / "deploy/monitoring/grafana/dashboards/overview/platform-overview.json"
CONTAINERS = ROOT / "deploy/monitoring/grafana/dashboards/containers/streaming-containers.json"
MONITORING_COMPOSE = ROOT / "docker-compose.streaming.monitoring.yml"
PRODUCTION_COMPOSE = ROOT / "docker-compose.streaming.production.yml"
CAMERA_TELEMETRY = ROOT / "deploy/monitoring/grafana/dashboards/infrastructure/streaming-camera-telemetry.json"


class StreamingMonitoringDashboardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dashboard = json.loads(DASHBOARD.read_text(encoding="utf-8"))
        cls.panels = {panel["title"]: panel for panel in cls.dashboard["panels"]}

    def test_dashboard_separates_host_and_container_series(self):
        self.assertIn("Host: CPU utilization", self.panels)
        self.assertIn("Host: Network throughput RX / TX", self.panels)
        self.assertTrue(all(panel["title"].startswith(("Host:", "Monitoring:")) for panel in self.dashboard["panels"]))
        containers = json.loads(CONTAINERS.read_text(encoding="utf-8"))
        self.assertTrue(all(panel["title"].startswith("Container") or panel["title"].startswith("Top ") or panel["title"].startswith("Restart ")
                            for panel in containers["panels"]))
        self.assertIn("container", {item["name"] for item in containers["templating"]["list"]})

    def test_resource_panels_show_current_mean_and_max_with_human_units(self):
        containers = json.loads(CONTAINERS.read_text(encoding="utf-8"))
        container_panels = {panel["title"]: panel for panel in containers["panels"]}
        for panel in (self.panels["Host: CPU utilization"], self.panels["Host: Available memory"],
                      self.panels["Host: Filesystem used"], container_panels["Container CPU cores"],
                      container_panels["Container memory working set"]):
            self.assertEqual(panel["options"]["legend"]["calcs"], ["lastNotNull", "mean", "max"])
        self.assertEqual(self.panels["Host: Available memory"]["fieldConfig"]["defaults"]["unit"], "bytes")
        self.assertEqual(self.panels["Host: Disk capacity"]["fieldConfig"]["defaults"]["unit"], "bytes")

    def test_network_panels_are_bits_per_second_with_explicit_directions(self):
        containers = json.loads(CONTAINERS.read_text(encoding="utf-8"))
        container_panels = {panel["title"]: panel for panel in containers["panels"]}
        for panel in (self.panels["Host: Network throughput RX / TX"], container_panels["Container network RX / TX"]):
            self.assertEqual(panel["fieldConfig"]["defaults"]["unit"], "bps")
            expressions = " ".join(target["expr"] for target in panel["targets"])
            self.assertIn("receive_bytes_total", expressions)
            self.assertIn("transmit_bytes_total", expressions)
            legends = " ".join(target["legendFormat"] for target in panel["targets"])
            self.assertIn("RX", legends)
            self.assertIn("TX", legends)

    def test_container_panels_retain_name_and_id_identity(self):
        containers = json.loads(CONTAINERS.read_text(encoding="utf-8"))
        panel_map = {panel["title"]: panel for panel in containers["panels"]}
        for title in ("Container CPU cores", "Container memory working set",
                      "Container network RX / TX", "Container disk read / write"):
            legends = " ".join(target["legendFormat"] for target in panel_map[title]["targets"])
            self.assertIn("{{name}}", legends)
            self.assertIn("{{service}}", legends)
            expressions = " ".join(target["expr"] for target in panel_map[title]["targets"])
            self.assertIn("docker-", expressions)
        self.assertIn("streaming_container_cpu_usage_seconds_total", " ".join(
            target["expr"] for target in panel_map["Container CPU cores"]["targets"]))
        self.assertIn("streaming_container_network_receive_bytes_total", " ".join(
            target["expr"] for target in panel_map["Container network RX / TX"]["targets"]))
        variable = next(item for item in containers["templating"]["list"] if item["name"] == "container")
        self.assertIn("streaming_container_cpu_usage_seconds_total", variable["query"])

    def test_node_exporter_uses_host_namespace_but_binds_only_private_bridge_gateway(self):
        overlay = MONITORING_COMPOSE.read_text(encoding="utf-8")
        node_exporter = overlay.split("  node-exporter:", 1)[1].split("\n  grafana:", 1)[0]
        self.assertIn("network_mode: host", node_exporter)
        self.assertIn("STREAMING_PRODUCTION_APP_GATEWAY_IP", node_exporter)
        self.assertIn("--web.listen-address=", node_exporter)
        self.assertNotIn("/proc/1/net:/host/proc/net", node_exporter)
        self.assertNotIn("ports:", node_exporter)
        self.assertIn('node-exporter-host:${STREAMING_PRODUCTION_APP_GATEWAY_IP', overlay)

    def test_cadvisor_uses_host_cgroup_namespace_without_docker_socket_or_privilege(self):
        overlay = MONITORING_COMPOSE.read_text(encoding="utf-8")
        cadvisor = overlay.split("  cadvisor:", 1)[1].split("\n  prometheus:", 1)[0]
        self.assertIn(
            "ghcr.io/google/cadvisor:v0.61.1@sha256:"
            "9def5b7a01cbf75bad93197bacc08f8e9139223c02083c940dbbd4811a48fb1b",
            cadvisor,
        )
        self.assertIn("cgroup: host", cadvisor)
        self.assertIn('"--docker_only=false"', cadvisor)
        self.assertNotIn("/var/run/docker.sock", cadvisor)
        self.assertNotIn("privileged: true", cadvisor)

    def test_grafana_disables_plugin_installs_updates_and_reporting(self):
        compose = MONITORING_COMPOSE.read_text(encoding="utf-8")
        for setting in (
            'GF_PLUGINS_PREINSTALL_DISABLED: "true"',
            'GF_PLUGINS_PLUGIN_ADMIN_ENABLED: "false"',
            'GF_ANALYTICS_REPORTING_ENABLED: "false"',
            'GF_ANALYTICS_CHECK_FOR_UPDATES: "false"',
            'GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES: "false"',
            'GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH: /var/lib/grafana/dashboards/overview/platform-overview.json',
            'group_add: ["65534"]',
        ):
            self.assertIn(setting, compose)

    def test_provisioned_dashboards_have_stable_uids_and_last_15m_range(self):
        for path, uid in ((OVERVIEW, "streaming-platform-overview"),
                          (DASHBOARD, "streaming-infra"),
                          (CONTAINERS, "streaming-containers")):
            dashboard = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(dashboard["uid"], uid)
            self.assertEqual(dashboard["time"], {"from": "now-15m", "to": "now"})
            self.assertEqual(dashboard["refresh"], "30s")

    def test_dashboard_providers_create_stable_folders(self):
        providers = (ROOT / "deploy/monitoring/grafana/provisioning/dashboards/default.yml").read_text()
        for folder in ("platform-overview", "streaming-infrastructure", "folder-streaming-containers"):
            self.assertIn(f"folderUid: {folder}", providers)

    def test_infrastructure_dashboard_panels_match_their_metric_families(self):
        for panel in self.dashboard["panels"]:
            title = panel["title"]
            expressions = " ".join(target["expr"] for target in panel.get("targets", []))
            if title.startswith("Host:"):
                self.assertNotIn("container_", expressions, title)
            if title.startswith("Monitoring:"):
                self.assertIn("up{", expressions, title)
        self.assertEqual(len(self.panels), len(self.dashboard["panels"]))

    def test_camera_telemetry_distinguishes_leases_delivery_and_application_bytes(self):
        camera = json.loads(CAMERA_TELEMETRY.read_text(encoding="utf-8"))
        panels = {panel["title"]: panel for panel in camera["panels"]}
        self.assertEqual(camera["uid"], "streaming-camera-telemetry")
        self.assertIn("Authorized playback sessions", panels)
        self.assertIn("Recent media delivery sessions", panels)
        self.assertIn("Application-served HLS traffic", panels)
        self.assertIn("Playback request rate", panels)
        self.assertIn("Playback errors", panels)
        authorized_expr = " ".join(target["expr"] for target in panels["Authorized playback sessions"]["targets"])
        active_expr = " ".join(target["expr"] for target in panels["Recent media delivery sessions"]["targets"])
        self.assertIn("max by(camera_id)", authorized_expr)
        self.assertIn("max by(camera_id)", active_expr)
        served = panels["Application-served HLS traffic"]
        self.assertIn("streaming_playback_application_served_bytes_total", served["targets"][0]["expr"])
        self.assertIn("not public edge", served["description"])
        self.assertIn("billable usage", served["description"])
        self.assertIn("paths_readers", panels["Active readers: unavailable"]["description"])

    def test_camera_telemetry_separates_final_edge_delivery_from_application_bytes(self):
        camera = json.loads(CAMERA_TELEMETRY.read_text(encoding="utf-8"))
        panels = {panel["title"]: panel for panel in camera["panels"]}
        self.assertIn("Actual edge delivery bitrate", panels)
        self.assertIn("Edge bytes in selected time range", panels)
        self.assertIn("Edge traffic over the last 24 hours", panels)
        self.assertIn("Attributed edge traffic by camera", panels)
        self.assertIn("Attributed edge traffic by tenant", panels)
        edge_expr = " ".join(target["expr"] for panel in panels.values() for target in panel.get("targets", []))
        self.assertIn("streaming_playback_delivery_bytes_total", edge_expr)
        self.assertIn("streaming_playback_application_served_bytes_total", edge_expr)
        self.assertNotIn("X-Streaming-Tenant-ID", edge_expr)


if __name__ == "__main__":
    unittest.main()
