import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class StreamingMonitoringApplicationScrapeTest(unittest.TestCase):
    def test_opt_in_config_preserves_infrastructure_and_media_targets(self):
        baseline = (ROOT / "deploy/monitoring/imac/prometheus.yml").read_text(encoding="utf-8")
        enabled = (ROOT / "deploy/monitoring/imac/prometheus-applications.yml").read_text(encoding="utf-8")
        for job in ("host", "cadvisor", "docker-containers", "mediamtx", "prometheus"):
            self.assertIn(f"job_name: {job}", baseline)
            self.assertIn(f"job_name: {job}", enabled)
        self.assertIn("mediamtx:9998", enabled)
        self.assertIn("stream-service:8094", enabled)
        self.assertIn("video-ingest-agent:8098", enabled)

    def test_application_authentication_reuses_protected_existing_secret_files(self):
        config = (ROOT / "deploy/monitoring/imac/prometheus-applications.yml").read_text(encoding="utf-8")
        stream = config.split("- job_name: stream-service", 1)[1].split("- job_name:", 1)[0]
        agent = config.split("- job_name: video-ingest-agent", 1)[1].split("- job_name:", 1)[0]
        self.assertIn("oauth2:", stream)
        self.assertIn("client_id: streaming-prometheus", stream)
        self.assertIn("client_secret_file: /run/secrets/streaming-monitoring-oidc-client-secret", stream)
        self.assertIn("token_url: http://keycloak:8080/realms/streaming/protocol/openid-connect/token", stream)
        self.assertIn("type: Bearer", agent)
        self.assertIn("credentials_file: /run/secrets/streaming-agent-metrics-token", agent)
        self.assertNotIn("client_secret:", config)
        self.assertNotIn("credentials:", config)

    def test_prometheus_alone_uses_a_dedicated_internal_application_network(self):
        compose = (ROOT / "docker-compose.imac-monitoring.yml").read_text(encoding="utf-8")
        prometheus = compose.split("  prometheus:", 1)[1].split("\n  grafana:", 1)[0]
        grafana = compose.split("  grafana:", 1)[1].split("\n  node-exporter:", 1)[0]
        network = compose.split("  application-observe:", 1)[1].split("\n  docker-api:", 1)[0]
        self.assertIn("application-observe", prometheus)
        self.assertNotIn("application-observe", grafana)
        self.assertIn("internal: true", network)
        self.assertNotIn("phase426b-imac18-2_default", compose)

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
