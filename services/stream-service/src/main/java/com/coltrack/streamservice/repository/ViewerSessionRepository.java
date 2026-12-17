package com.coltrack.streamservice.repository;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import java.sql.Timestamp;
import java.time.Instant;
import java.util.List;
import java.util.Optional;
import java.util.UUID;
import java.util.LinkedHashMap;
import java.util.Map;

@Repository
public class ViewerSessionRepository {
    private final JdbcTemplate jdbc;

    public ViewerSessionRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    public Optional<ViewerSession> findByCredentialHash(byte[] credentialHash) {
        return jdbc.query("""
                SELECT session_id, tenant_id, broadcast_id, user_id, expires_at, revoked_at
                FROM viewer_sessions WHERE credential_hash = ?
                """, rs -> rs.next() ? Optional.of(new ViewerSession(
                rs.getObject("session_id", UUID.class), rs.getObject("tenant_id", UUID.class),
                rs.getObject("broadcast_id", UUID.class), rs.getObject("user_id", UUID.class),
                rs.getTimestamp("expires_at").toInstant(),
                rs.getTimestamp("revoked_at") == null ? null : rs.getTimestamp("revoked_at").toInstant())) : Optional.empty(),
                credentialHash);
    }

    public void create(UUID sessionId, UUID tenantId, UUID broadcastId, UUID userId,
                       byte[] credentialHash, Instant now, Instant expiresAt) {
        jdbc.update("""
                INSERT INTO viewer_sessions
                    (session_id, tenant_id, broadcast_id, user_id, credential_hash,
                     created_at, last_seen_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, sessionId, tenantId, broadcastId, userId, credentialHash,
                Timestamp.from(now), Timestamp.from(now), Timestamp.from(expiresAt));
    }

    public void renew(UUID previousSessionId, UUID nextSessionId, Instant now, Instant expiresAt) {
        jdbc.update("""
                UPDATE viewer_sessions
                SET session_id = ?, last_seen_at = ?, expires_at = ?, revoked_at = NULL
                WHERE session_id = ?
                """, nextSessionId, Timestamp.from(now), Timestamp.from(expiresAt), previousSessionId);
    }

    public void renew(UUID sessionId, Instant now, Instant expiresAt) {
        jdbc.update("""
                UPDATE viewer_sessions SET last_seen_at = ?, expires_at = ?
                WHERE session_id = ? AND revoked_at IS NULL
                """, Timestamp.from(now), Timestamp.from(expiresAt), sessionId);
    }

    public boolean isActive(UUID sessionId, UUID tenantId, UUID broadcastId, UUID userId, Instant now) {
        List<Boolean> rows = jdbc.query("""
                SELECT EXISTS (
                    SELECT 1 FROM viewer_sessions
                    WHERE session_id = ? AND tenant_id = ? AND broadcast_id = ?
                      AND user_id IS NOT DISTINCT FROM ?
                      AND revoked_at IS NULL AND expires_at > ?
                )
                """, (rs, row) -> rs.getBoolean(1), sessionId, tenantId, broadcastId, userId, Timestamp.from(now));
        return !rows.isEmpty() && rows.getFirst();
    }

    public boolean revoke(UUID sessionId, Instant now) {
        return jdbc.update("UPDATE viewer_sessions SET revoked_at = ? WHERE session_id = ? AND revoked_at IS NULL",
                Timestamp.from(now), sessionId) > 0;
    }

    public java.util.Map<com.coltrack.streamservice.metrics.PlaybackTelemetry.EntityKey, Long> countActiveByCamera(
            Instant now, int maximumEntities) {
        return jdbc.query("""
                SELECT s.tenant_id, b.camera_id, COUNT(*) AS active_count
                FROM viewer_sessions s
                JOIN broadcasts b ON b.id = s.broadcast_id AND b.tenant_id = s.tenant_id
                WHERE s.revoked_at IS NULL AND s.expires_at > ?
                GROUP BY s.tenant_id, b.camera_id
                ORDER BY s.tenant_id, b.camera_id
                LIMIT ?
                """, rs -> {
            java.util.Map<com.coltrack.streamservice.metrics.PlaybackTelemetry.EntityKey, Long> counts = new LinkedHashMap<>();
            while (rs.next()) counts.put(new com.coltrack.streamservice.metrics.PlaybackTelemetry.EntityKey(
                    rs.getObject("tenant_id", UUID.class), rs.getObject("camera_id", UUID.class)),
                    rs.getLong("active_count"));
            return counts;
        }, Timestamp.from(now), Math.max(1, maximumEntities));
    }

    public CleanupResult deleteExpiredBatch(Instant now, int batchSize) {
        Map<com.coltrack.streamservice.metrics.PlaybackTelemetry.EntityKey, Long> expiredByEntity = jdbc.query("""
                WITH expired AS (
                    SELECT session_id FROM viewer_sessions
                    WHERE expires_at <= ? AND revoked_at IS NULL
                    ORDER BY expires_at, session_id
                    LIMIT ? FOR UPDATE SKIP LOCKED
                ), deleted AS (
                    DELETE FROM viewer_sessions s USING expired e WHERE s.session_id = e.session_id
                    RETURNING s.tenant_id, s.broadcast_id
                )
                SELECT d.tenant_id, b.camera_id, COUNT(*) AS expired_count
                FROM deleted d LEFT JOIN broadcasts b ON b.id = d.broadcast_id AND b.tenant_id = d.tenant_id
                GROUP BY d.tenant_id, b.camera_id
                """, rs -> {
            Map<com.coltrack.streamservice.metrics.PlaybackTelemetry.EntityKey, Long> counts = new LinkedHashMap<>();
            while (rs.next()) counts.put(new com.coltrack.streamservice.metrics.PlaybackTelemetry.EntityKey(
                    rs.getObject("tenant_id", UUID.class), rs.getObject("camera_id", UUID.class)),
                    rs.getLong("expired_count"));
            return counts;
        }, Timestamp.from(now), batchSize);
        int expired = expiredByEntity.values().stream().mapToInt(Long::intValue).sum();
        int revoked = jdbc.update("""
                WITH revoked AS (
                    SELECT session_id FROM viewer_sessions
                    WHERE revoked_at IS NOT NULL
                    ORDER BY revoked_at, session_id
                    LIMIT ? FOR UPDATE SKIP LOCKED
                )
                DELETE FROM viewer_sessions s USING revoked r WHERE s.session_id = r.session_id
                """, batchSize);
        return new CleanupResult(expired, revoked, expiredByEntity);
    }

    public record CleanupResult(int expired, int revoked,
                                Map<com.coltrack.streamservice.metrics.PlaybackTelemetry.EntityKey, Long> expiredByEntity) {}

    public record ViewerSession(UUID sessionId, UUID tenantId, UUID broadcastId, UUID userId,
                                Instant expiresAt, Instant revokedAt) {
        public boolean expiredAt(Instant now) { return !expiresAt.isAfter(now); }
        public boolean revoked() { return revokedAt != null; }
    }
}
