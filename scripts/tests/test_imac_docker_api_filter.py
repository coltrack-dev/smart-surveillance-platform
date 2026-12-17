import importlib.util
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
FILTER = ROOT / "deploy/monitoring/imac/docker-api-filter.py"
COMPOSE = ROOT / "docker-compose.imac-monitoring.yml"
SPEC = importlib.util.spec_from_file_location("imac_docker_api_filter", FILTER)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class ImacDockerApiFilterTest(unittest.TestCase):
    def allowed(self, method, target, headers=None, allowed_ids=()):
        return MODULE.allowed_request(method, target, headers or {}, allowed_ids)

    def test_allows_only_running_container_list_and_one_shot_stats(self):
        container_id = "a" * 64
        self.assertTrue(self.allowed("GET", "/v1.44/containers/json?all=0"))
        self.assertTrue(self.allowed("GET", f"/v1.44/containers/{container_id}/stats?stream=false", allowed_ids={container_id}))

    def test_rejects_container_creation_exec_modification_and_deletion(self):
        container_id = "a" * 64
        cases = (
            ("POST", "/v1.44/containers/create"),
            ("POST", f"/v1.44/containers/{container_id}/exec"),
            ("POST", f"/v1.44/exec/{container_id}/start"),
            ("POST", f"/v1.44/containers/{container_id}/start"),
            ("POST", f"/v1.44/containers/{container_id}/update"),
            ("PATCH", f"/v1.44/containers/{container_id}/update"),
            ("PUT", f"/v1.44/containers/{container_id}/archive?path=/tmp"),
            ("DELETE", f"/v1.44/containers/{container_id}"),
        )
        for method, path in cases:
            with self.subTest(method=method, path=path):
                self.assertFalse(self.allowed(method, path))

    def test_rejects_inspection_logs_archives_and_process_metadata(self):
        container_id = "b" * 64
        for suffix in ("json", "logs", "archive/path", "export", "top", "changes"):
            with self.subTest(suffix=suffix):
                self.assertFalse(self.allowed("GET", f"/v1.44/containers/{container_id}/{suffix}"))
        for target in ("/v1.44/secrets", "/v1.44/volumes", "/v1.44/images/json", "/v1.44/networks"):
            with self.subTest(target=target):
                self.assertFalse(self.allowed("GET", target))

    def test_rejects_wide_queries_invalid_ids_other_versions_and_request_bodies(self):
        container_id = "c" * 64
        denied = (
            "/v1.44/containers/json?all=1",
            "/v1.44/containers/json?all=0&size=1",
            f"/v1.44/containers/{container_id}/stats?stream=true",
            f"/v1.43/containers/{container_id}/stats?stream=false",
            "/v1.44/containers/not-an-id/stats?stream=false",
        )
        for target in denied:
            with self.subTest(target=target):
                self.assertFalse(self.allowed("GET", target))
        self.assertFalse(self.allowed("GET", "/v1.44/containers/json?all=0", {"Content-Length": "1"}))
        self.assertFalse(self.allowed("GET", "/v1.44/containers/json?all=0", {"Transfer-Encoding": "chunked"}))

    def test_container_list_is_project_scoped_and_drops_secret_bearing_metadata(self):
        allowed_id = "d" * 64
        unrelated_id = "e" * 64
        result, ids = MODULE.sanitize_container_list([
            {"Id": allowed_id, "Names": ["/streaming-stream-service-1"],
             "Labels": {"com.docker.compose.project": "phase426b-imac18-2",
                        "com.docker.compose.service": "stream-service", "secret.label": "do-not-export"},
             "Config": {"Env": ["PASSWORD=do-not-export"]}, "Mounts": [{"Source": "/host/secret"}]},
            {"Id": unrelated_id, "Names": ["/unrelated-db"],
             "Labels": {"com.docker.compose.project": "unrelated-project",
                        "com.docker.compose.service": "database"}},
        ], {"phase426b-imac18-2", "streaming-monitoring"})
        self.assertEqual(ids, {allowed_id})
        self.assertEqual(result, [{"Id": allowed_id, "Names": ["/phase426b-imac18-2-stream-service-dddddddddddd"],
                                   "Labels": {"com.docker.compose.project": "phase426b-imac18-2",
                                              "com.docker.compose.service": "stream-service"}}])
        self.assertNotIn("PASSWORD", repr(result))
        self.assertNotIn("secret.label", repr(result))
        self.assertNotIn(unrelated_id, repr(result))
        self.assertNotIn("/host/secret", repr(result))

    def test_stats_requires_id_from_recent_allowlisted_container_list(self):
        container_id = "f" * 64
        target = f"/v1.44/containers/{container_id}/stats?stream=false"
        self.assertFalse(self.allowed("GET", target))
        self.assertFalse(self.allowed("GET", target, allowed_ids={"a" * 64}))
        self.assertTrue(self.allowed("GET", target, allowed_ids={container_id}))

    def test_malformed_container_metadata_is_dropped(self):
        result, ids = MODULE.sanitize_container_list([
            {"Id": [], "Labels": {}, "Names": ["/bad"]},
            {"Id": "a" * 64, "Labels": ["not", "a", "map"]},
            {"Id": "b" * 64, "Labels": {"com.docker.compose.project": [],
                                             "com.docker.compose.service": "svc"}},
        ])
        self.assertEqual(result, [])
        self.assertEqual(ids, set())

    def test_compose_isolates_proxy_and_filter_with_resource_and_privilege_limits(self):
        compose = COMPOSE.read_text(encoding="utf-8")
        monitoring = compose.split("  monitoring:", 1)[1].split("  streaming-observe:", 1)[0]
        proxy = compose.split("  docker-api-proxy:", 1)[1].split("\n  docker-container-exporter:", 1)[0]
        exporter = compose.split("  docker-container-exporter:", 1)[1].split("\n  docker-api-filter:", 1)[0]
        request_filter = compose.split("  docker-api-filter:", 1)[1].split("\n  cadvisor:", 1)[0]
        self.assertIn("networks: [docker-api]", proxy)
        self.assertIn("networks: [monitoring, docker-collector]", exporter)
        self.assertIn("networks: [docker-api, docker-collector]", request_filter)
        self.assertIn("internal: true", compose.split("  docker-api:", 1)[1].split("  docker-collector:", 1)[0])
        self.assertIn("internal: true", compose.split("  docker-collector:", 1)[1])
        self.assertIn("internal: ${MONITORING_NETWORK_INTERNAL:-true}", monitoring)
        self.assertIn('user: "65534:65534"', request_filter)
        self.assertIn('read_only: true', request_filter)
        self.assertIn('cap_drop: ["ALL"]', request_filter)
        self.assertIn("mem_limit: 64m", request_filter)
        self.assertIn("cpus: 0.1", request_filter)
        self.assertIn('security_opt: ["no-new-privileges:true"]', request_filter)
        self.assertNotIn("ports:", proxy + request_filter)
        self.assertNotIn("privileged: true", proxy + request_filter)


if __name__ == "__main__":
    unittest.main()
