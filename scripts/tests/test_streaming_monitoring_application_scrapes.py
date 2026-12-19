import unittest
import importlib.util
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def load_monitoring_helper():
    spec = importlib.util.spec_from_file_location("streaming_monitoring_helper", ROOT / "scripts/streaming-monitoring.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class StreamingMonitoringApplicationScrapeTest(unittest.TestCase):
    def test_opt_in_config_preserves_infrastructure_and_media_targets(self):
        baseline = (ROOT / "deploy/monitoring/imac/prometheus.yml").read_text(encoding="utf-8")
        enabled = (ROOT / "deploy/monitoring/imac/prometheus-applications.yml").read_text(encoding="utf-8")
        for job in ("host", "cadvisor", "docker-containers", "mediamtx", "prometheus"):
            self.assertIn(f"job_name: {job}", baseline)
            self.assertIn(f"job_name: {job}", enabled)
        self.assertIn("mediamtx:9998", enabled)
        self.assertIn("stream-service:8094", enabled)
        self.assertIn("camera-gateway:8080", enabled)
        self.assertIn("video-ingest-agent:8098", enabled)

    def test_application_authentication_reuses_protected_existing_secret_files(self):
        config = (ROOT / "deploy/monitoring/imac/prometheus-applications.yml").read_text(encoding="utf-8")
        stream = config.split("- job_name: stream-service", 1)[1].split("- job_name:", 1)[0]
        gateway = config.split("- job_name: camera-gateway", 1)[1].split("- job_name:", 1)[0]
        agent = config.split("- job_name: video-ingest-agent", 1)[1].split("- job_name:", 1)[0]
        self.assertIn("oauth2:", stream)
        self.assertIn("client_id: streaming-prometheus", stream)
        self.assertIn("client_secret_file: /run/secrets/streaming-monitoring-oidc-client-secret", stream)
        self.assertIn("token_url: http://keycloak:8080/realms/streaming/protocol/openid-connect/token", stream)
        self.assertIn("oauth2:", gateway)
        self.assertIn("client_id: streaming-prometheus", gateway)
        self.assertIn("client_secret_file: /run/secrets/streaming-monitoring-oidc-client-secret", gateway)
        self.assertIn("token_url: http://keycloak:8080/realms/streaming/protocol/openid-connect/token", gateway)
        self.assertIn("type: Bearer", agent)
        self.assertIn("credentials_file: /run/secrets/streaming-agent-metrics-token", agent)
        self.assertNotIn("client_secret:", config)
        self.assertNotIn("credentials:", config)

    def test_runtime_scraper_targets_include_camera_gateway_and_acceptance_checks_four_dashboards(self):
        helper = (ROOT / "scripts/streaming-monitoring.py").read_text(encoding="utf-8")
        self.assertIn('"camera-gateway": "camera-gateway"', helper)
        self.assertIn('expected_jobs.extend(("stream-service", "camera-gateway", "video-ingest-agent"))', helper)
        self.assertIn('expected = {container_id[:12] for container_id in compose_container_ids("prometheus")}', helper)
        for uid in ("streaming-platform-overview", "streaming-infra", "streaming-containers",
                    "streaming-camera-telemetry"):
            self.assertIn(f'"{uid}"', helper)
        for metric in ("video_ingest_camera_process_cpu_utilization_ratio",
                       "video_ingest_camera_process_resident_memory_bytes",
                       "video_ingest_camera_process_running",
                       "video_ingest_camera_process_restarts_total",
                       "streaming_playback_authorized_sessions",
                       "streaming_playback_application_served_bytes_total"):
            self.assertIn(metric, helper)

    def test_application_preservation_guard_declares_exact_thirteen_service_inventory(self):
        helper = (ROOT / "scripts/streaming-monitoring.py").read_text(encoding="utf-8")
        self.assertIn('APPLICATION_SERVICES = frozenset({', helper)
        self.assertIn('APP_SERVICES = len(APPLICATION_SERVICES)', helper)
        self.assertIn('set(containers) != APPLICATION_SERVICES', helper)

    def test_stale_monitoring_baseline_has_explicit_safe_refresh_action(self):
        helper = (ROOT / "scripts/streaming-monitoring.py").read_text(encoding="utf-8")
        playbook = (ROOT / "deploy/ansible/deploy-streaming-monitoring.yml").read_text(encoding="utf-8")
        refresh = helper.split("def refresh_application_baseline():", 1)[1].split("\ndef preflight", 1)[0]
        self.assertIn("first = {\"containers\": app_snapshot(), \"mediamtx\": mediamtx_snapshot()}", refresh)
        self.assertIn("second = {\"containers\": app_snapshot(), \"mediamtx\": mediamtx_snapshot()}", refresh)
        self.assertIn("application-baseline-prior-", refresh)
        self.assertIn("refresh-baseline", playbook)

    def test_monitoring_network_reconciliation_is_project_scoped_and_preserves_volumes_and_apps(self):
        helper = (ROOT / "scripts/streaming-monitoring.py").read_text(encoding="utf-8")
        playbook = (ROOT / "deploy/ansible/deploy-streaming-monitoring.yml").read_text(encoding="utf-8")
        compose = (ROOT / "docker-compose.imac-monitoring.yml").read_text(encoding="utf-8")
        reconcile = helper.split("def reconcile_monitoring_network():", 1)[1].split("\ndef service_status", 1)[0]
        self.assertIn("monitoring_network_internal: false", playbook)
        self.assertIn("MONITORING_NETWORK_INTERNAL={{ monitoring_network_internal | bool | lower }}", playbook)
        self.assertIn("'reconcile-network'", playbook.split("- name: Install independent monitoring project files", 1)[1].split("- name: Install only the reviewed", 1)[0])
        self.assertIn("labels.get(\"com.docker.compose.project\") != PROJECT", reconcile)
        self.assertIn("persistent_volume_snapshot()", reconcile)
        self.assertIn("app_snapshot()", reconcile)
        self.assertIn('["docker", "network", "rm", "streaming-monitoring-net"]', reconcile)
        self.assertIn('"--force-recreate", "--pull", "never"', reconcile)
        self.assertIn("def host_monitoring_ports_ready():", helper)
        self.assertNotIn('"-v"', reconcile)
        self.assertIn("internal: ${MONITORING_NETWORK_INTERNAL:-true}", compose)

    def test_prometheus_alone_uses_a_dedicated_internal_application_network(self):
        compose = (ROOT / "docker-compose.imac-monitoring.yml").read_text(encoding="utf-8")
        prometheus = compose.split("  prometheus:", 1)[1].split("\n  grafana:", 1)[0]
        grafana = compose.split("  grafana:", 1)[1].split("\n  node-exporter:", 1)[0]
        network = compose.split("  application-observe:", 1)[1].split("\n  docker-api:", 1)[0]
        self.assertIn("application-observe", prometheus)
        self.assertNotIn("application-observe", grafana)
        self.assertIn("internal: true", network)
        self.assertNotIn("phase426b-imac18-2_default", compose)

    def test_monitoring_scrape_targets_have_explicit_network_dns_aliases(self):
        compose = (ROOT / "docker-compose.imac-monitoring.yml").read_text(encoding="utf-8")
        exporter = compose.split("  docker-container-exporter:", 1)[1].split("\n  docker-api-filter:", 1)[0]
        cadvisor = compose.split("  cadvisor:", 1)[1].split("\nsecrets:", 1)[0]
        self.assertIn("aliases: [docker-container-exporter]", exporter)
        self.assertIn("aliases: [cadvisor]", cadvisor)

    def test_network_inventory_normalizes_full_docker_ids_to_compose_ps_ids(self):
        helper = load_monitoring_helper()
        source = (ROOT / "scripts/streaming-monitoring.py").read_text(encoding="utf-8")
        members = {f"{index:064x}": {"Name": f"container-{index}"} for index in (1, 2)}
        expected = {f"{index:064x}"[:12] for index in (1, 2)}
        self.assertEqual(helper.network_container_ids({"Containers": members}), expected)
        self.assertIn("connected_ids = network_container_ids(network_json[0])", source)
        self.assertIn("collector_ids = network_container_ids(collector_json[0])", source)

    def test_standalone_acceptance_installs_current_monitoring_helper(self):
        playbook = (ROOT / "deploy/ansible/deploy-streaming-monitoring.yml").read_text(encoding="utf-8")
        self.assertIn("when: monitoring_action in ['acceptance', 'camera-telemetry', 'refresh-baseline']", playbook)

    def test_ansible_is_opt_in_fails_closed_and_offers_application_only_rollback(self):
        playbook = (ROOT / "deploy/ansible/deploy-streaming-monitoring.yml").read_text(encoding="utf-8")
        self.assertIn("monitoring_application_scraping_enabled: false", playbook)
        self.assertIn("'0400', '0600'", playbook)
        self.assertIn("no_log: true", playbook)
        self.assertIn("Copy the existing application credentials without generating or rotating them", playbook)
        self.assertIn("application-rollback", playbook)
        self.assertIn("streaming-monitoring.py\", application-rollback", playbook)

    def test_vmware_runtime_actions_are_local_only_parameterized_and_inventory_scoped(self):
        playbook = (ROOT / "deploy/ansible/deploy-streaming-monitoring.yml").read_text(encoding="utf-8")
        helper = (ROOT / "scripts/streaming-monitoring.py").read_text(encoding="utf-8")
        runner = (ROOT / "scripts/phase44c4a2-vmware-combined-acceptance.py").read_text(encoding="utf-8")
        self.assertIn("runtime-deploy", playbook)
        self.assertIn("runtime-rollback", playbook)
        self.assertIn("monitoring_runtime_expected_containers", playbook)
        self.assertIn("application-attach", helper)
        self.assertIn("MONITORING_APPLICATION_NETWORK", helper)
        self.assertIn("MONITORING_APPLICATION_TARGETS", helper)
        self.assertIn("does not exactly match its configured acceptance inventory", helper)
        self.assertIn("phase426b-imac18-2", helper)
        self.assertIn("ansible-playbook", runner)
        self.assertIn('"-c", "local"', runner)
        self.assertIn("--pull", runner)
        self.assertIn("never", runner)
        self.assertIn('"down", "--remove-orphans"', runner)
        self.assertNotIn('"-v"', runner)

    def test_application_rollback_recreates_only_prometheus_for_atomic_config_restore(self):
        helper = (ROOT / "scripts/streaming-monitoring.py").read_text(encoding="utf-8")
        rollback = helper.split("def application_rollback():", 1)[1].split("\ndef main():", 1)[0]
        self.assertIn('"--force-recreate"', rollback)
        self.assertIn('"--pull", "never"', rollback)
        self.assertIn('"prometheus"', rollback)


if __name__ == "__main__":
    unittest.main()
