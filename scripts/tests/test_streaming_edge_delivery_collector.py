import importlib.util
import json
import unittest
import uuid
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
COLLECTOR_PATH = ROOT / "deploy/monitoring/streaming-edge-delivery-collector.py"
STREAMING_EDGE = ROOT / "deploy/nginx/streaming-edge.conf.j2"
STREAMING_ANSIBLE = ROOT / "deploy/ansible/deploy-streaming.yml"
SPEC = importlib.util.spec_from_file_location("streaming_edge_delivery_collector", COLLECTOR_PATH)
collector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(collector)


class StreamingEdgeDeliveryCollectorTest(unittest.TestCase):
    def setUp(self):
        self.metrics = collector.DeliveryMetrics(max_entities=2)
        self.tenant_a = str(uuid.uuid4())
        self.camera_a = str(uuid.uuid4())
        self.tenant_b = str(uuid.uuid4())
        self.camera_b = str(uuid.uuid4())

    def event(self, **changes):
        event = {
            "tenant_id": self.tenant_a,
            "camera_id": self.camera_a,
            "media_kind": "segment",
            "method": "GET",
            "status": 200,
            "body_bytes_sent": 4096,
            "request_completion": "OK",
        }
        event.update(changes)
        return json.dumps(event)

    def test_counts_response_bytes_by_trusted_tenant_camera_and_media_kind(self):
        self.metrics.consume(self.event())
        self.metrics.consume(self.event(media_kind="playlist", body_bytes_sent=240))
        scrape = self.metrics.exposition().decode()
        self.assertIn(
            f'streaming_playback_delivery_bytes_total{{tenant_id="{self.tenant_a}",camera_id="{self.camera_a}",media_kind="segment"}} 4096',
            scrape,
        )
        self.assertIn('media_kind="playlist"', scrape)

    def test_partial_response_counts_actual_body_and_head_has_no_body_bytes(self):
        self.metrics.consume(self.event(status=206, body_bytes_sent=1024, request_completion=""))
        self.metrics.consume(self.event(method="HEAD", body_bytes_sent=0))
        scrape = self.metrics.exposition().decode()
        self.assertIn(
            f'streaming_playback_delivery_bytes_total{{tenant_id="{self.tenant_a}",camera_id="{self.camera_a}",media_kind="segment"}} 1024',
            scrape,
        )
        self.assertIn('method="HEAD"', scrape)
        self.assertIn('method="GET"', scrape)

    def test_retries_count_each_response_and_errors_remain_unattributed(self):
        self.metrics.consume(self.event())
        self.metrics.consume(self.event())
        self.metrics.consume(self.event(status=403, body_bytes_sent=64))
        scrape = self.metrics.exposition().decode()
        self.assertIn(
            f'streaming_playback_delivery_bytes_total{{tenant_id="{self.tenant_a}",camera_id="{self.camera_a}",media_kind="segment"}} 8192',
            scrape,
        )
        self.assertIn('streaming_playback_edge_errors_total{tenant_id="unattributed",camera_id="unattributed",media_kind="segment",status_class="4xx"} 1', scrape)

    def test_invalid_or_spoofed_attribution_is_not_trusted(self):
        self.metrics.consume(self.event(tenant_id="attacker", camera_id=self.camera_a))
        self.metrics.consume(self.event(tenant_id=self.tenant_a, camera_id="attacker"))
        scrape = self.metrics.exposition().decode()
        self.assertNotIn(f'tenant_id="{self.tenant_a}"', scrape)
        self.assertNotIn(f'camera_id="{self.camera_a}"', scrape)
        self.assertIn('tenant_id="unattributed"', scrape)
        self.assertNotIn("attacker", scrape)

    def test_entity_limit_falls_back_to_unattributed_without_growing_series(self):
        self.metrics.consume(self.event())
        self.metrics.consume(self.event(tenant_id=self.tenant_b, camera_id=self.camera_b))
        self.metrics.consume(self.event(tenant_id=str(uuid.uuid4()), camera_id=str(uuid.uuid4())))
        scrape = self.metrics.exposition().decode()
        self.assertEqual(len(self.metrics.entities), 2)
        self.assertIn('streaming_edge_delivery_collector_dropped_events_total{reason="entity_limit"} 1', scrape)
        self.assertIn('tenant_id="unattributed",camera_id="unattributed",media_kind="segment"', scrape)

    def test_invalid_events_are_dropped_with_fixed_reason_and_no_payload_echo(self):
        raw_sensitive = '{"query":"synthetic-token","media_kind":"secret"}'
        self.metrics.consume(raw_sensitive)
        self.metrics.consume("not-json")
        scrape = self.metrics.exposition().decode()
        self.assertIn('streaming_edge_delivery_collector_dropped_events_total{reason="invalid_event"} 1', scrape)
        self.assertIn('streaming_edge_delivery_collector_dropped_events_total{reason="invalid_json"} 1', scrape)
        self.assertNotIn("synthetic-token", scrape)

    def test_entity_caps_keep_both_camera_and_tenant_attribution(self):
        self.metrics.consume(self.event())
        self.metrics.consume(self.event(tenant_id=self.tenant_b, camera_id=self.camera_b))
        self.assertEqual(len(self.metrics.entities), 2)
        scrape = self.metrics.exposition().decode()
        self.assertIn(self.tenant_a, scrape)
        self.assertIn(self.camera_b, scrape)

    def test_edge_templates_emit_only_sanitized_events_and_hide_internal_headers(self):
        source = STREAMING_EDGE.read_text(encoding="utf-8")
        self.assertIn("streaming_delivery", source)
        self.assertIn("proxy_hide_header X-Streaming-Tenant-ID", source)
        self.assertIn("proxy_hide_header X-Streaming-Camera-ID", source)
        self.assertIn("error_log /dev/null emerg;", source)
        log_format = STREAMING_EDGE.read_text(encoding="utf-8").split("log_format streaming_delivery", 1)[1]
        self.assertIn("$upstream_http_x_streaming_tenant_id", log_format)
        self.assertIn("$upstream_http_x_streaming_camera_id", log_format)
        for forbidden in ("$request_uri", "$remote_addr", "$http_authorization", "$http_cookie", "$http_x_streaming_tenant_id"):
            self.assertNotIn(forbidden, log_format)

    def test_ansible_precreates_restricted_log_before_reloading_nginx(self):
        tasks = STREAMING_ANSIBLE.read_text(encoding="utf-8")
        precreate = tasks.index("Create the restricted final-edge event log before enabling access logging")
        reload_nginx = tasks.index("Enable Nginx only after application readiness")
        self.assertLess(precreate, reload_nginx)
        block = tasks[precreate:reload_nginx]
        self.assertIn("group: adm", block)
        self.assertIn('mode: "0640"', block)


if __name__ == "__main__":
    unittest.main()
