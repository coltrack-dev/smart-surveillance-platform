package com.coltrack.streamservice.metrics;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import io.micrometer.prometheusmetrics.PrometheusConfig;
import io.micrometer.prometheusmetrics.PrometheusMeterRegistry;
import io.prometheus.metrics.model.registry.PrometheusRegistry;
import org.junit.jupiter.api.Test;

import java.time.Duration;
import java.util.Map;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;

class PlaybackTelemetryEntityTest {
    @Test
    void prometheusMetricFamiliesUseConsistentLabelKeysForGlobalAndAttributedSeries() {
        var registry = new PrometheusMeterRegistry(PrometheusConfig.DEFAULT, new PrometheusRegistry(),
                io.micrometer.core.instrument.Clock.SYSTEM);
        UUID tenant = UUID.randomUUID();
        UUID camera = UUID.randomUUID();
        var telemetry = new PlaybackTelemetry(registry, 4, Duration.ofHours(1));

        telemetry.applicationServedBytes("segment", 100, tenant, camera);
        telemetry.sessionEvent("started", PlaybackTelemetry.Reason.CREATED, tenant, camera);
        telemetry.deliveryRequest("segment", "success", tenant, camera);
        telemetry.deliveryError("segment", "upstream", tenant, camera);

        String scrape = registry.scrape();
        assertTrue(scrape.contains("tenant_id=\"" + tenant + "\""));
        assertTrue(scrape.contains("camera_id=\"" + camera + "\""));
        assertTrue(scrape.contains("tenant_id=\"unattributed\""));
        assertTrue(scrape.contains("camera_id=\"unattributed\""));
        assertTrue(scrape.contains("streaming_playback_application_served_bytes_total"));
        assertTrue(scrape.contains("streaming_playback_session_events_total"));
        assertTrue(scrape.contains("streaming_playback_delivery_requests_total"));
        assertTrue(scrape.contains("streaming_playback_delivery_errors_total"));
    }

    @Test
    void aggregatesMultipleViewersByTrustedTenantAndCameraWithoutIdentityLabels() {
        var registry = new SimpleMeterRegistry();
            var telemetry = new PlaybackTelemetry(registry, 4, Duration.ofHours(1));
            UUID tenantA = UUID.randomUUID();
            UUID cameraA = UUID.randomUUID();
            UUID tenantB = UUID.randomUUID();
            UUID cameraB = UUID.randomUUID();

            telemetry.sessionEvents("started", PlaybackTelemetry.Reason.CREATED, tenantA, cameraA, 2);
            telemetry.sessionEvent("started", PlaybackTelemetry.Reason.CREATED, tenantB, cameraB);
            telemetry.applicationServedBytes("segment", 100, tenantA, cameraA);
            telemetry.deliveryRequest("segment", "success", tenantA, cameraA);

            assertEquals(2.0, registry.get("streaming_playback_session_events")
                    .tag("tenant_id", tenantA.toString()).tag("camera_id", cameraA.toString())
                    .tag("event", "started").counter().count());
            assertEquals(1.0, registry.get("streaming_playback_session_events")
                    .tag("tenant_id", tenantB.toString()).tag("camera_id", cameraB.toString())
                    .tag("event", "started").counter().count());
            assertEquals(100.0, registry.get("streaming_playback_application_served_bytes")
                    .tag("tenant_id", tenantA.toString()).tag("camera_id", cameraA.toString())
                    .tag("media_kind", "segment").counter().count());
            assertFalse(registry.getMeters().stream().flatMap(meter -> meter.getId().getTags().stream())
                    .map(tag -> tag.getKey()).anyMatch(key -> key.equals("session_id") || key.equals("user_id")
                            || key.equals("token") || key.equals("ip") || key.equals("url")));
    }

    @Test
    void refreshesSharedGaugesAndCleansInactiveEntityMeters() throws InterruptedException {
        var registry = new SimpleMeterRegistry();
            UUID tenant = UUID.randomUUID();
            UUID camera = UUID.randomUUID();
            var telemetry = new PlaybackTelemetry(registry, 2, Duration.ofMillis(1));
            var key = new PlaybackTelemetry.EntityKey(tenant, camera);
            telemetry.sessionEvent("started", PlaybackTelemetry.Reason.CREATED, tenant, camera);
            telemetry.refreshAuthorizedSessions(Map.of(key, 2L));
            telemetry.refreshActiveDeliverySessions(Map.of(key, 1L));

            assertEquals(2.0, registry.get("streaming_playback_authorized_sessions")
                    .tag("tenant_id", tenant.toString()).tag("camera_id", camera.toString()).gauge().value());
            assertEquals(1.0, registry.get("streaming_playback_active_delivery_sessions")
                    .tag("tenant_id", tenant.toString()).tag("camera_id", camera.toString()).gauge().value());

            telemetry.refreshAuthorizedSessions(Map.of());
            telemetry.refreshActiveDeliverySessions(Map.of());
            Thread.sleep(5);
            telemetry.cleanupInactiveEntities();
            assertNull(registry.find("streaming_playback_authorized_sessions")
                    .tag("tenant_id", tenant.toString()).tag("camera_id", camera.toString()).gauge());
            telemetry.sessionEvent("started", PlaybackTelemetry.Reason.CREATED, tenant, camera);
            assertEquals(1.0, registry.get("streaming_playback_session_events")
                    .tag("tenant_id", tenant.toString()).tag("camera_id", camera.toString())
                    .tag("event", "started").counter().count(), "retired meters reset after entity cleanup");
    }

    @Test
    void enforcesPerInstanceEntitySeriesBudgetWithoutRejectingPlaybackTelemetryCalls() {
        var registry = new SimpleMeterRegistry();
            var telemetry = new PlaybackTelemetry(registry, 1, Duration.ofHours(1));
            UUID tenant = UUID.randomUUID();
            UUID camera = UUID.randomUUID();
            telemetry.applicationServedBytes("segment", 10, tenant, camera);
            telemetry.refreshActiveDeliverySessions(Map.of(new PlaybackTelemetry.EntityKey(tenant, camera), 1L));
            telemetry.applicationServedBytes("segment", 10, UUID.randomUUID(), UUID.randomUUID());

            assertEquals(1.0, registry.get("streaming_playback_metric_entity_limit").counter().count());
            assertEquals(20.0, registry.get("streaming_playback_application_served_bytes")
                    .tag("tenant_id", "unattributed").tag("camera_id", "unattributed")
                    .tag("media_kind", "segment").counter().count());
    }
}
