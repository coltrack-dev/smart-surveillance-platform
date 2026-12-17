import importlib.util
import sys
import unittest
from unittest.mock import MagicMock, patch
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))


def load_script(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


image_prep = load_script("image_prep", "scripts/pull-streaming-infrastructure-if-missing.py")
deploy_status = load_script("deploy_status", "scripts/streaming-deploy-status.py")
deploy_preflight = load_script("deploy_preflight", "scripts/streaming-deploy-preflight.py")
monitoring_stop = load_script("monitoring_stop", "scripts/stop-streaming-monitoring.py")


class StreamingMonitoringLifecycleTest(unittest.TestCase):
    def test_local_image_preparation_includes_optional_monitoring_pair(self):
        core = {name: {} for name in image_prep.REQUIRED_SERVICES}
        self.assertEqual(set(image_prep.selected_services(core)), image_prep.REQUIRED_SERVICES)

        monitoring = dict(core, grafana={}, cadvisor={})
        self.assertEqual(set(image_prep.selected_services(monitoring)),
                         image_prep.REQUIRED_SERVICES | image_prep.OPTIONAL_MONITORING_SERVICES)
        with self.assertRaisesRegex(ValueError, "both Grafana and cAdvisor"):
            image_prep.selected_services(dict(core, grafana={}))

    def test_deploy_status_uses_profile_argument_and_requires_grafana_health(self):
        self.assertTrue(deploy_status.monitoring_enabled(["--profile", "monitoring", "--env-file", "prod.env"]))
        self.assertTrue(deploy_status.monitoring_enabled(["--profile=monitoring"]))
        self.assertFalse(deploy_status.monitoring_enabled(["--env-file", "/secure/monitoring.env"]))

        rows = [{"Service": "grafana", "Health": "healthy"},
                {"Service": "cadvisor", "Health": "starting"}]
        self.assertEqual(deploy_status.unhealthy_monitoring_services(rows, True), ["cadvisor"])
        self.assertEqual(deploy_status.unhealthy_monitoring_services(rows, False), [])

    def test_loopback_port_preflight_rejects_conflicts_and_non_loopback_bindings(self):
        port = 33000
        config = {"services": {"grafana": {"ports": [{"host_ip": "127.0.0.1",
                                                          "published": str(port)}]}}}
        probe = MagicMock()
        probe.bind.side_effect = OSError("synthetic port conflict")
        context = MagicMock()
        context.__enter__.return_value = probe
        with patch.object(deploy_preflight.socket, "socket", return_value=context):
            with self.assertRaises(OSError):
                deploy_preflight.check_loopback_ports(config, set())
            self.assertEqual(deploy_preflight.check_loopback_ports(config, {("127.0.0.1", port)}), 1)

        with self.assertRaisesRegex(ValueError, "loopback"):
            deploy_preflight.check_loopback_ports(
                {"services": {"grafana": {"ports": [{"host_ip": "0.0.0.0", "published": "3000"}]}}},
                set())

    def test_host_network_node_exporter_listener_is_private_and_conflict_checked(self):
        config = {"services": {"node-exporter": {
            "network_mode": "host",
            "command": ["--web.listen-address=10.254.60.1:9100"],
        }}}
        with patch.object(deploy_preflight.socket, "socket") as make_socket:
            probe = make_socket.return_value.__enter__.return_value
            self.assertEqual(deploy_preflight.check_host_network_listeners(config, set()), 1)
            probe.bind.assert_called_once_with(("0.0.0.0", 9100))
            probe.reset_mock()
            self.assertEqual(deploy_preflight.check_host_network_listeners(config,
                                                                           {("10.254.60.1", 9100)}), 1)
            probe.bind.assert_not_called()

        config["services"]["node-exporter"]["command"] = ["--web.listen-address=0.0.0.0:9100"]
        with self.assertRaisesRegex(ValueError, "private address"):
            deploy_preflight.check_host_network_listeners(config, set())

        config["services"]["node-exporter"]["command"] = ["--web.listen-address=10.254.60.1:9100"]
        with patch.object(deploy_preflight.socket, "socket") as make_socket:
            make_socket.return_value.__enter__.return_value.bind.side_effect = OSError("occupied")
            with self.assertRaisesRegex(OSError, "occupied"):
                deploy_preflight.check_host_network_listeners(config, set())

    def test_monitoring_disable_stops_only_project_monitoring_labels(self):
        commands = []

        def fake_run(command, **_kwargs):
            commands.append(command)
            if command[1] == "stop":
                return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()
            service = next((item.rsplit("=", 1)[1] for item in command if item.startswith("label=com.docker.compose.service=")), "")
            container_id = {"grafana": "grafana-id", "cadvisor": "cadvisor-id"}.get(service, "")
            return type("Result", (), {"returncode": 0, "stdout": container_id, "stderr": ""})()

        with patch.object(monitoring_stop.subprocess, "run", side_effect=fake_run):
            stopped = monitoring_stop.stop_services("streaming-prod")
        self.assertEqual(set(stopped), {"grafana", "cadvisor"})
        stop_command = commands[-1]
        self.assertEqual(stop_command[:4], ["docker", "stop", "--time", "10"])
        self.assertEqual(set(stop_command[4:]), {"grafana-id", "cadvisor-id"})
        self.assertTrue(all("label=com.docker.compose.project=streaming-prod" in command
                            for command in commands[:-1]))

    def test_playbook_wires_conditional_overlay_validation_port_check_and_disable_stop(self):
        playbook = (ROOT / "deploy/ansible/deploy-streaming.yml").read_text(encoding="utf-8")
        self.assertEqual(playbook.count("docker-compose.streaming.monitoring.yml"), 2)
        self.assertIn("(['--monitoring'] if streaming_monitoring_enabled | bool else [])", playbook)
        self.assertIn("streaming_preflight_script, '--ports-only'", playbook)
        self.assertIn("Stop only this project's monitoring containers when disabled", playbook)
        self.assertIn("stop-streaming-monitoring.py", playbook)
        self.assertIn("Wait for Grafana and cAdvisor health when monitoring is enabled", playbook)
        self.assertIn("loop: [grafana, cadvisor]", playbook)
        self.assertNotIn("'down', 'prometheus'", playbook)
        self.assertLess(playbook.index("Validate secrets and immutable image references"),
                        playbook.index("Start optional private monitoring profile"))
        self.assertLess(playbook.index("Verify production Compose loopback port availability"),
                        playbook.index("Start databases, broker, limiter, media and identity dependencies"))

        monitor_start = playbook.split("- name: Start optional private monitoring profile", 1)[1].split(
            "- name: Stop only this project's monitoring containers", 1)[0]
        self.assertIn("changed_when:", monitor_start)
        self.assertIn("register: streaming_monitoring_start", monitor_start)
        self.assertIn("when: streaming_monitoring_enabled | bool", monitor_start)

    def test_monitoring_overlay_persistent_volume_remains_project_scoped(self):
        overlay = (ROOT / "docker-compose.streaming.monitoring.yml").read_text(encoding="utf-8")
        self.assertIn("streaming-grafana-data:/var/lib/grafana", overlay)
        self.assertIn("volumes:\n  streaming-grafana-data: {}", overlay)
        self.assertNotIn("external: true", overlay)


if __name__ == "__main__":
    unittest.main()
