package com.coltrack.streamservice.metrics;

import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.Meter;
import org.springframework.beans.factory.annotation.Autowired;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.beans.factory.annotation.Value;

import java.time.Duration;
import java.time.Instant;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicLong;

/** Playback audit and metrics use fixed labels and never include viewer credentials or URLs. */
@Component
public class PlaybackTelemetry {
    private static final Logger log = LoggerFactory.getLogger(PlaybackTelemetry.class);
    private final MeterRegistry meters;
    private final Map<EntityKey, EntityMeters> entities = new ConcurrentHashMap<>();
    private final int maxEntities;
    private final Duration entityIdleTtl;

    @Autowired
    public PlaybackTelemetry(MeterRegistry meters,
                             @Value("${streaming.playback.telemetry.max-entities:128}") int maxEntities,
                             @Value("${streaming.playback.telemetry.entity-idle-ttl:PT24H}") Duration entityIdleTtl) {
        this.meters = meters;
        this.maxEntities = Math.max(1, maxEntities);
        this.entityIdleTtl = entityIdleTtl.isNegative() || entityIdleTtl.isZero()
                ? Duration.ofHours(24) : entityIdleTtl;
    }

    public PlaybackTelemetry(MeterRegistry meters) { this(meters, 128, Duration.ofHours(24)); }

    public void sessionEvent(String event, Reason reason, UUID tenantId, UUID cameraId) {
        sessionEvents(event, reason, tenantId, cameraId, 1);
    }

    public void sessionEvents(String event, Reason reason, UUID tenantId, UUID cameraId, long count) {
        if (!EVENTS.contains(event)) return;
        if (count <= 0) return;
        afterCommit(() -> safely(() -> {
            meters.counter("streaming_playback_session_events", "tenant_id", UNATTRIBUTED,
                    "camera_id", UNATTRIBUTED, "event", event, "reason", reason.label()).increment(count);
            EntityMeters entity = entity(tenantId, cameraId);
            if (entity != null) entity.counter("streaming_playback_session_events", "event", event,
                    "reason", reason.label()).increment(count);
        }));
    }

    public void deliveryRequest(String mediaKind, String outcome, UUID tenantId, UUID cameraId) {
        if (!MEDIA_KINDS.contains(mediaKind) || !REQUEST_OUTCOMES.contains(outcome)) return;
        safely(() -> {
            meters.counter("streaming_playback_delivery_requests", "tenant_id", UNATTRIBUTED,
                    "camera_id", UNATTRIBUTED, "media_kind", mediaKind,
                    "outcome", outcome).increment();
            EntityMeters entity = entity(tenantId, cameraId);
            if (entity != null) entity.counter("streaming_playback_delivery_requests", "media_kind", mediaKind,
                    "outcome", outcome).increment();
        });
    }

    public void applicationServedBytes(String mediaKind, long bytes, UUID tenantId, UUID cameraId) {
        if (!MEDIA_KINDS.contains(mediaKind) || bytes <= 0) return;
        safely(() -> {
            meters.counter("streaming_playback_application_served_bytes", "tenant_id", UNATTRIBUTED,
                    "camera_id", UNATTRIBUTED, "media_kind", mediaKind).increment(bytes);
            EntityMeters entity = entity(tenantId, cameraId);
            if (entity != null) entity.counter("streaming_playback_application_served_bytes",
                    "media_kind", mediaKind).increment(bytes);
        });
    }

    public void deliveryError(String mediaKind, String reason, UUID tenantId, UUID cameraId) {
        if (!MEDIA_KINDS.contains(mediaKind) || !ERROR_REASONS.contains(reason)) return;
        safely(() -> {
            meters.counter("streaming_playback_delivery_errors", "tenant_id", UNATTRIBUTED,
                    "camera_id", UNATTRIBUTED, "media_kind", mediaKind, "reason", reason).increment();
            EntityMeters entity = entity(tenantId, cameraId);
            if (entity != null) entity.counter("streaming_playback_delivery_errors",
                    "media_kind", mediaKind, "reason", reason).increment();
        });
    }

    public void refreshAuthorizedSessions(Map<EntityKey, Long> counts) {
        safely(() -> {
            counts.forEach((key, count) -> {
                EntityMeters entity = entity(key.tenantId(), key.cameraId());
                if (entity != null) entity.authorized.set(Math.max(0, count));
            });
            entities.forEach((key, entity) -> entity.authorized.set(counts.getOrDefault(key, 0L)));
        });
    }

    public void refreshActiveDeliverySessions(Map<EntityKey, Long> counts) {
        safely(() -> {
            counts.forEach((key, count) -> {
                EntityMeters entity = entity(key.tenantId(), key.cameraId());
                if (entity != null) entity.activeDelivery.set(Math.max(0, count));
            });
            entities.forEach((key, entity) -> entity.activeDelivery.set(counts.getOrDefault(key, 0L)));
        });
    }

    public void removeEntity(UUID tenantId, UUID cameraId) {
        safely(() -> {
            EntityMeters removed = entities.remove(new EntityKey(tenantId, cameraId));
            if (removed != null) removed.registered.forEach(meters::remove);
        });
    }

    public void cleanupInactiveEntities() {
        Instant cutoff = Instant.now().minus(entityIdleTtl);
        entities.forEach((key, value) -> {
            if (value.authorized.get() == 0 && value.activeDelivery.get() == 0
                    && value.lastTouched.isBefore(cutoff) && entities.remove(key, value)) {
                value.registered.forEach(meters::remove);
            }
        });
    }

    public int maxEntities() { return maxEntities; }

    public void telemetryFailure() {
        safely(() -> meters.counter("streaming_playback_telemetry_failures").increment());
    }

    private EntityMeters entity(UUID tenantId, UUID cameraId) {
        if (tenantId == null || cameraId == null) return null;
        EntityKey key = new EntityKey(tenantId, cameraId);
        EntityMeters existing = entities.get(key);
        if (existing != null) {
            existing.lastTouched = Instant.now();
            return existing;
        }
        synchronized (entities) {
            existing = entities.get(key);
            if (existing != null) return existing;
            if (entities.size() >= maxEntities) {
                Map.Entry<EntityKey, EntityMeters> idle = entities.entrySet().stream()
                        .filter(entry -> entry.getValue().authorized.get() == 0
                                && entry.getValue().activeDelivery.get() == 0)
                        .min(java.util.Comparator.comparing(entry -> entry.getValue().lastTouched))
                        .orElse(null);
                if (idle == null || !entities.remove(idle.getKey(), idle.getValue())) {
                    meters.counter("streaming_playback_metric_entity_limit").increment();
                    return null;
                }
                idle.getValue().registered.forEach(meters::remove);
            }
            EntityMeters created = new EntityMeters(tenantId, cameraId);
            entities.put(key, created);
            return created;
        }
    }

    private static final java.util.Set<String> EVENTS = java.util.Set.of("started", "renewed", "terminated");
    private static final java.util.Set<String> MEDIA_KINDS = java.util.Set.of("playlist", "segment", "other");
    private static final java.util.Set<String> REQUEST_OUTCOMES = java.util.Set.of("success", "denied", "not_found",
            "upstream_error", "throttled", "internal_error");
    private static final java.util.Set<String> ERROR_REASONS = java.util.Set.of("denied", "not_found", "upstream",
            "throttled", "internal");
    private static final String UNATTRIBUTED = "unattributed";

    private static void safely(Runnable action) {
        try { action.run(); } catch (RuntimeException ignored) { /* Telemetry must never affect playback. */ }
    }

    public record EntityKey(UUID tenantId, UUID cameraId) {}

    private final class EntityMeters {
        private final List<Meter> registered = new CopyOnWriteArrayList<>();
        private final AtomicLong authorized = new AtomicLong();
        private final AtomicLong activeDelivery = new AtomicLong();
        private final UUID tenantId;
        private final UUID cameraId;
        private volatile Instant lastTouched = Instant.now();

        private EntityMeters(UUID tenantId, UUID cameraId) {
            this.tenantId = tenantId;
            this.cameraId = cameraId;
            String[] identity = {"tenant_id", tenantId.toString(), "camera_id", cameraId.toString()};
            registered.add(Gauge.builder("streaming_playback_authorized_sessions", authorized, AtomicLong::get)
                    .description("Authorized logical viewer leases; shared database snapshot, not proof of media delivery")
                    .tags(identity).register(meters));
            registered.add(Gauge.builder("streaming_playback_active_delivery_sessions", activeDelivery, AtomicLong::get)
                    .description("Unique logical sessions with successful segment responses within the inactivity TTL")
                    .tags(identity).register(meters));
        }

        private Counter counter(String name, String... tags) {
            String[] all = new String[4 + tags.length];
            all[0] = "tenant_id"; all[1] = tenantId.toString();
            all[2] = "camera_id"; all[3] = cameraId.toString();
            System.arraycopy(tags, 0, all, 4, tags.length);
            Counter counter = meters.counter(name, all);
            registered.add(counter);
            lastTouched = Instant.now();
            return counter;
        }
    }

    public void sessionAdmission(String outcome, String visibility, Reason reason) {
        report(outcome.equals("denied"), () -> {
            meters.counter("playback_session_admissions", "outcome", outcome,
                    "visibility", visibility, "reason", reason.label()).increment();
            log.info("playback_audit action=session_admission outcome={} visibility={} reason={}",
                    outcome, visibility, reason.label());
        });
    }

    public void grantRenewal(String outcome, Reason reason) {
        report(outcome.equals("failed"), () -> {
            meters.counter("playback_grant_renewals", "outcome", outcome, "reason", reason.label()).increment();
            log.info("playback_audit action=grant_renewal outcome={} reason={}", outcome, reason.label());
        });
    }

    public void grantIssued(String outcome, Reason reason) {
        report(outcome.equals("denied"), () -> {
            meters.counter("playback_grants", "outcome", outcome, "reason", reason.label()).increment();
            log.info("playback_audit action=grant_issuance outcome={} reason={}", outcome, reason.label());
        });
    }

    public void sessionsRevoked(Reason reason, int count) {
        afterCommit(() -> {
            meters.counter("playback_sessions_revocation_attempts", "reason", reason.label(),
                    "outcome", count > 0 ? "revoked" : "none").increment();
            if (count <= 0) return;
            meters.counter("playback_sessions_revoked", "reason", reason.label()).increment(count);
            meters.counter("playback_grant_revocation_events", "reason", reason.label()).increment();
            log.info("playback_audit action=session_revocation outcome=revoked reason={} count={}",
                    reason.label(), count);
            log.info("playback_audit action=grant_revocation outcome=revoked reason={} affected_sessions={}",
                    reason.label(), count);
        });
    }

    public void sessionsExpired(int count) {
        if (count <= 0) return;
        afterCommit(() -> {
            meters.counter("playback_sessions_expired").increment(count);
            log.info("playback_audit action=session_expiry outcome=expired count={}", count);
        });
    }

    public void hlsUpstreamTimeout() {
        meters.counter("hls_upstream_requests", "outcome", "timeout").increment();
        log.warn("playback_audit action=hls_upstream outcome=timeout");
    }

    public void hlsUpstreamRejected(UpstreamRejection reason) {
        meters.counter("hls_upstream_rejections", "reason", reason.label()).increment();
        log.warn("playback_audit action=hls_upstream outcome=rejected reason={}", reason.label());
    }

    public void hlsUpstreamSaturated() {
        meters.counter("hls_upstream_requests", "outcome", "saturated").increment();
        log.warn("playback_audit action=hls_upstream outcome=saturated");
    }

    private static void afterCommit(Runnable action) {
        if (!TransactionSynchronizationManager.isSynchronizationActive()) {
            action.run();
            return;
        }
        TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
            @Override public void afterCommit() { action.run(); }
        });
    }

    public void afterCommitAction(Runnable action) { afterCommit(() -> safely(action)); }

    private static void report(boolean immediate, Runnable action) {
        if (immediate) action.run();
        else afterCommit(action);
    }

    public enum Reason {
        CREATED("created"), ACTIVE_RENEWAL("active_renewal"), EXPIRED_REPLACEMENT("expired_replacement"),
        PRIVATE_POLICY("private_policy"), QUOTA_EXCEEDED("quota_exceeded"), SESSION_EXPIRED("session_expired"),
        QUOTA_UNAVAILABLE("quota_unavailable"), BROADCAST_OFFLINE("broadcast_offline"),
        NOT_FOUND("not_found"), INVALID_CREDENTIAL("invalid_credential"),
        SESSION_CONFLICT("session_conflict"), DATABASE_OR_INTERNAL("database_or_internal"),
        EXPLICIT_RELEASE("explicit_release"), BROADCAST_DISABLED("broadcast_disabled"),
        VISIBILITY_CHANGED("visibility_changed"), BROADCAST_DELETED("broadcast_deleted"),
        LEGACY_TOKEN_ISSUED("legacy_token_issued");

        private final String label;
        Reason(String label) { this.label = label; }
        public String label() { return label; }
    }

    public enum UpstreamRejection {
        OVERSIZED_RESPONSE("oversized_response"), REDIRECT("redirect"),
        UPSTREAM_STATUS("upstream_status"), MALFORMED_PLAYLIST("malformed_playlist"),
        EMPTY_RESPONSE("empty_response");

        private final String label;
        UpstreamRejection(String label) { this.label = label; }
        public String label() { return label; }
    }
}
