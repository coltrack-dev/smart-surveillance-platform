package com.coltrack.streamservice.metrics;

import org.junit.jupiter.api.Test;
import org.springframework.data.redis.core.HashOperations;
import org.springframework.data.redis.core.StringRedisTemplate;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;

import java.time.Duration;
import java.util.Map;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.*;

class PlaybackDeliveryTrackerTest {
    @SuppressWarnings("unchecked")
    @Test
    void multipleReplicasObserveOneSharedLogicalSessionAndExpireStaleActivity() {
        StringRedisTemplate redis = mock(StringRedisTemplate.class);
        HashOperations<String, Object, Object> hashes = mock(HashOperations.class);
        when(redis.opsForHash()).thenReturn(hashes);
        UUID session = UUID.randomUUID();
        UUID tenant = UUID.randomUUID();
        UUID camera = UUID.randomUUID();
        when(hashes.entries("streaming:playback:telemetry:v1:active-sessions"))
                .thenReturn(Map.of(session.toString(), tenant + "|" + camera + "|" + System.currentTimeMillis()));

        var firstRegistry = new SimpleMeterRegistry();
        var secondRegistry = new SimpleMeterRegistry();
            var first = new PlaybackDeliveryTracker(redis, new PlaybackTelemetry(firstRegistry),
                    Duration.ofSeconds(90), 100);
            var second = new PlaybackDeliveryTracker(redis, new PlaybackTelemetry(secondRegistry),
                    Duration.ofSeconds(90), 100);
            try {
                first.refresh();
                second.refresh();

                assertEquals(1.0, firstRegistry.get("streaming_playback_active_delivery_sessions")
                        .tag("tenant_id", tenant.toString()).tag("camera_id", camera.toString()).gauge().value());
                assertEquals(1.0, secondRegistry.get("streaming_playback_active_delivery_sessions")
                        .tag("tenant_id", tenant.toString()).tag("camera_id", camera.toString()).gauge().value());
                verify(hashes, times(2)).entries("streaming:playback:telemetry:v1:active-sessions");
            } finally {
                first.close();
                second.close();
            }
    }

    @SuppressWarnings("unchecked")
    @Test
    void staleAndMalformedSharedStateIsRemovedAndNotCounted() {
        StringRedisTemplate redis = mock(StringRedisTemplate.class);
        HashOperations<String, Object, Object> hashes = mock(HashOperations.class);
        when(redis.opsForHash()).thenReturn(hashes);
        UUID session = UUID.randomUUID();
        when(hashes.entries("streaming:playback:telemetry:v1:active-sessions")).thenReturn(Map.of(
                session.toString(), UUID.randomUUID() + "|" + UUID.randomUUID() + "|1",
                "malformed", "nope"));

        var registry = new SimpleMeterRegistry();
            var tracker = new PlaybackDeliveryTracker(redis, new PlaybackTelemetry(registry),
                    Duration.ofSeconds(1), 100);
            try {
                tracker.refresh();
                verify(hashes, times(2)).delete(eq("streaming:playback:telemetry:v1:active-sessions"), any());
                assertEquals(0, registry.getMeters().stream()
                        .filter(meter -> meter.getId().getName().equals("streaming_playback_active_delivery_sessions"))
                        .count());
            } finally {
                tracker.close();
            }
    }
}
