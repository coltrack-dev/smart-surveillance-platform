package com.coltrack.streamservice.metrics;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import jakarta.annotation.PreDestroy;
import java.time.Duration;
import java.time.Instant;
import java.util.HashMap;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

/** Shared, expiring session activity state. Redis telemetry failures are deliberately fail-open. */
@Component
public class PlaybackDeliveryTracker {
    private static final String STATE_KEY = "streaming:playback:telemetry:v1:active-sessions";
    private static final DefaultRedisScript<Long> UPSERT = new DefaultRedisScript<>("""
            if redis.call('HEXISTS', KEYS[1], ARGV[1]) == 0
              and redis.call('HLEN', KEYS[1]) >= tonumber(ARGV[4]) then return 0 end
            redis.call('HSET', KEYS[1], ARGV[1], ARGV[2] .. '|' .. ARGV[3] .. '|' .. ARGV[5])
            redis.call('PEXPIRE', KEYS[1], ARGV[6])
            return 1
            """, Long.class);

    private final StringRedisTemplate redis;
    private final PlaybackTelemetry telemetry;
    private final long inactivityTtlMillis;
    private final int maxActiveSessions;
    private final long stateTtlMillis;
    private final ThreadPoolExecutor executor = new ThreadPoolExecutor(1, 1, 0, TimeUnit.MILLISECONDS,
            new ArrayBlockingQueue<>(1024), task -> {
                Thread thread = new Thread(task, "playback-telemetry");
                thread.setDaemon(true);
                return thread;
            }, new ThreadPoolExecutor.AbortPolicy());

    public PlaybackDeliveryTracker(StringRedisTemplate redis, PlaybackTelemetry telemetry,
                                   @Value("${streaming.playback.telemetry.inactivity-ttl:PT90S}") Duration inactivityTtl,
                                   @Value("${streaming.playback.telemetry.max-active-sessions:10000}") int maxActiveSessions) {
        this.redis = redis;
        this.telemetry = telemetry;
        this.inactivityTtlMillis = Math.max(1000, inactivityTtl.toMillis());
        this.maxActiveSessions = Math.max(1, maxActiveSessions);
        this.stateTtlMillis = Math.max(this.inactivityTtlMillis * 2, 60_000);
    }

    /** Call only after an authorized, non-empty media segment has been fully processed. */
    public void segmentServed(UUID sessionId, UUID tenantId, UUID cameraId) {
        if (sessionId == null || tenantId == null || cameraId == null) return;
        submit(() -> {
            Long stored = redis.execute(UPSERT, java.util.List.of(STATE_KEY), sessionId.toString(),
                    tenantId.toString(), cameraId.toString(), Integer.toString(maxActiveSessions),
                    Long.toString(System.currentTimeMillis()), Long.toString(stateTtlMillis));
            if (stored == null || stored == 0) telemetry.telemetryFailure();
        });
    }

    public void revokeSession(UUID sessionId) {
        if (sessionId != null) submit(() -> redis.opsForHash().delete(STATE_KEY, sessionId.toString()));
    }

    public void revokeEntity(UUID tenantId, UUID cameraId) {
        if (tenantId == null || cameraId == null) return;
        submit(() -> {
            Map<Object, Object> records = redis.opsForHash().entries(STATE_KEY);
            records.forEach((session, value) -> {
                if (belongsTo(value, tenantId, cameraId)) redis.opsForHash().delete(STATE_KEY, session);
            });
        });
    }

    public void removeEntity(UUID tenantId, UUID cameraId) {
        if (tenantId == null || cameraId == null) return;
        submit(() -> {
            Map<Object, Object> records = redis.opsForHash().entries(STATE_KEY);
            records.forEach((session, value) -> {
                if (belongsTo(value, tenantId, cameraId)) redis.opsForHash().delete(STATE_KEY, session);
            });
        });
        telemetry.removeEntity(tenantId, cameraId);
    }

    @Scheduled(fixedDelayString = "${streaming.playback.telemetry.refresh-interval:PT15S}", initialDelayString = "PT10S")
    public void refresh() {
        try {
            long cutoff = System.currentTimeMillis() - inactivityTtlMillis;
            Map<EntityKey, Long> counts = new HashMap<>();
            Map<Object, Object> records = redis.opsForHash().entries(STATE_KEY);
            records.forEach((session, value) -> {
                try {
                    String[] fields = String.valueOf(value).split("\\|", -1);
                    if (fields.length != 3) {
                        redis.opsForHash().delete(STATE_KEY, session);
                        return;
                    }
                    long lastSeen = Long.parseLong(fields[2]);
                    if (lastSeen <= cutoff) {
                        redis.opsForHash().delete(STATE_KEY, session);
                        return;
                    }
                    EntityKey entity = new EntityKey(UUID.fromString(fields[0]), UUID.fromString(fields[1]));
                    counts.merge(entity, 1L, Long::sum);
                } catch (RuntimeException malformed) {
                    redis.opsForHash().delete(STATE_KEY, session);
                }
            });
            if (records.isEmpty()) redis.delete(STATE_KEY);
            telemetry.refreshActiveDeliverySessions(toTelemetryKeys(counts));
        } catch (RuntimeException unavailable) {
            telemetry.telemetryFailure();
        }
    }

    private static Map<PlaybackTelemetry.EntityKey, Long> toTelemetryKeys(Map<EntityKey, Long> source) {
        Map<PlaybackTelemetry.EntityKey, Long> result = new HashMap<>();
        source.forEach((key, count) -> result.put(new PlaybackTelemetry.EntityKey(key.tenantId, key.cameraId), count));
        return result;
    }

    private static boolean belongsTo(Object value, UUID tenantId, UUID cameraId) {
        if (value == null) return false;
        String prefix = tenantId + "|" + cameraId + "|";
        return String.valueOf(value).startsWith(prefix);
    }

    private void submit(Runnable task) {
        try {
            executor.execute(() -> {
                try { task.run(); }
                catch (RuntimeException unavailable) { telemetry.telemetryFailure(); }
            });
        } catch (RuntimeException saturated) {
            telemetry.telemetryFailure();
        }
    }

    @PreDestroy
    public void close() { executor.shutdownNow(); }

    private record EntityKey(UUID tenantId, UUID cameraId) {}
}
