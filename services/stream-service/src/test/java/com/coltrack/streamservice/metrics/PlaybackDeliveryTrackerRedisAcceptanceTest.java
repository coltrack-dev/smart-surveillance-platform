package com.coltrack.streamservice.metrics;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;
import org.springframework.data.redis.connection.RedisPassword;
import org.springframework.data.redis.connection.RedisStandaloneConfiguration;
import org.springframework.data.redis.connection.lettuce.LettuceConnectionFactory;
import org.springframework.data.redis.core.StringRedisTemplate;

import java.time.Duration;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;

/** Opt-in integration check: starts no containers and connects only to the test Redis endpoint supplied by the operator. */
class PlaybackDeliveryTrackerRedisAcceptanceTest {
    @Test
    void twoInstancesAtomicallyDeduplicateOneSessionAndExpireItByInactivity() throws Exception {
        String portValue = System.getProperty("streaming.test.redis.port",
                System.getenv("STREAMING_TEST_REDIS_PORT"));
        Assumptions.assumeTrue(portValue != null && portValue.matches("[0-9]{1,5}"),
                "Set streaming.test.redis.port to an isolated test Redis endpoint");
        String password = System.getProperty("streaming.test.redis.password",
                System.getenv().getOrDefault("STREAMING_TEST_REDIS_PASSWORD", ""));
        RedisStandaloneConfiguration configuration = new RedisStandaloneConfiguration("127.0.0.1",
                Integer.parseInt(portValue));
        if (!password.isBlank()) configuration.setPassword(RedisPassword.of(password));
        LettuceConnectionFactory factory = new LettuceConnectionFactory(configuration);
        factory.afterPropertiesSet();
        StringRedisTemplate redis = new StringRedisTemplate(factory);
        redis.afterPropertiesSet();
        var firstRegistry = new SimpleMeterRegistry();
        var secondRegistry = new SimpleMeterRegistry();
        var first = new PlaybackDeliveryTracker(redis, new PlaybackTelemetry(firstRegistry),
                Duration.ofMillis(300), 100);
        var second = new PlaybackDeliveryTracker(redis, new PlaybackTelemetry(secondRegistry),
                Duration.ofMillis(300), 100);
        UUID sessionId = UUID.randomUUID();
        UUID tenantId = UUID.randomUUID();
        UUID cameraId = UUID.randomUUID();
        try {
            first.segmentServed(sessionId, tenantId, cameraId);
            second.segmentServed(sessionId, tenantId, cameraId);
            long deadline = System.nanoTime() + Duration.ofSeconds(5).toNanos();
            while (redis.opsForHash().size("streaming:playback:telemetry:v1:active-sessions") != 1
                    && System.nanoTime() < deadline) Thread.sleep(20);
            assertEquals(1L, redis.opsForHash().size("streaming:playback:telemetry:v1:active-sessions"));

            first.refresh();
            second.refresh();
            assertEquals(1.0, firstRegistry.get("streaming_playback_active_delivery_sessions")
                    .tag("tenant_id", tenantId.toString()).tag("camera_id", cameraId.toString()).gauge().value());
            assertEquals(1.0, secondRegistry.get("streaming_playback_active_delivery_sessions")
                    .tag("tenant_id", tenantId.toString()).tag("camera_id", cameraId.toString()).gauge().value());

            Thread.sleep(1_100);
            first.refresh();
            assertEquals(0.0, firstRegistry.get("streaming_playback_active_delivery_sessions")
                    .tag("tenant_id", tenantId.toString()).tag("camera_id", cameraId.toString()).gauge().value());
        } finally {
            first.close();
            second.close();
            factory.destroy();
        }
    }
}
