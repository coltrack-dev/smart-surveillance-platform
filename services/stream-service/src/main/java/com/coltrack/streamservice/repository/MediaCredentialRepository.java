package com.coltrack.streamservice.repository;

import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaCredentialRecord;
import com.coltrack.streamservice.media.MediaCredentialState;
import com.coltrack.streamservice.media.MediaCredentialSession;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.ConnectionCallback;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.stereotype.Repository;

import java.sql.Timestamp;
import java.sql.PreparedStatement;
import java.time.Instant;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

@Repository
public class MediaCredentialRepository {
    private static final RowMapper<MediaCredentialRecord> ROW_MAPPER = (rs, row) -> new MediaCredentialRecord(
            rs.getObject("credential_id", UUID.class), rs.getObject("camera_id", UUID.class),
            rs.getObject("tenant_id", UUID.class), MediaCredentialAction.valueOf(rs.getString("action")),
            rs.getInt("generation"), rs.getBytes("secret_hash"), rs.getBytes("secret_nonce"),
            rs.getBytes("secret_ciphertext"), MediaCredentialState.valueOf(rs.getString("state")),
            rs.getTimestamp("created_at").toInstant(), rs.getString("created_by"), rs.getString("updated_by"),
            instant(rs.getTimestamp("activated_at")), instant(rs.getTimestamp("expires_at")),
            instant(rs.getTimestamp("retirement_at")), instant(rs.getTimestamp("retired_at")),
            instant(rs.getTimestamp("expired_at")), instant(rs.getTimestamp("revoked_at")), rs.getTimestamp("updated_at").toInstant(),
            rs.getObject("agent_id", UUID.class), nullableLong(rs, "assignment_generation"), nullableLong(rs, "session_epoch"),
            rs.getString("observed_state"), rs.getString("observed_session_id"), instant(rs.getTimestamp("observed_at")));

    private final JdbcTemplate jdbc;

    public MediaCredentialRepository(JdbcTemplate jdbc) { this.jdbc = jdbc; }

    /** Serializes first issuance even when no credential row exists to lock yet. */
    public void lockProvisioningScope(UUID cameraId, MediaCredentialAction action) {
        jdbc.execute((ConnectionCallback<Void>) connection -> {
            try (PreparedStatement statement = connection.prepareStatement("SELECT pg_advisory_xact_lock(?, ?)")) {
                statement.setInt(1, cameraId.hashCode());
                statement.setInt(2, action.ordinal() + 1);
                statement.execute();
            }
            return null;
        });
    }

    public void create(MediaCredentialRecord record) {
        jdbc.update("""
                INSERT INTO media_credentials
                    (credential_id, camera_id, tenant_id, action, generation, secret_hash, secret_nonce,
                     secret_ciphertext, state, created_at, created_by, updated_by, activated_at, expires_at,
                     retirement_at, retired_at, expired_at, revoked_at, updated_at, active_slot, overlap_slot,
                     agent_id, assignment_generation, session_epoch, observed_state, observed_session_id, observed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, record.credentialId(), record.cameraId(), record.tenantId(), record.action().name(),
                record.generation(), record.secretHash(), record.secretNonce(), record.secretCiphertext(),
                record.state().name(), Timestamp.from(record.createdAt()), record.createdBy(), record.updatedBy(),
                timestamp(record.activatedAt()), timestamp(record.expiresAt()), timestamp(record.retirementAt()),
                timestamp(record.retiredAt()), timestamp(record.expiredAt()), timestamp(record.revokedAt()), Timestamp.from(record.updatedAt()),
                record.state() == MediaCredentialState.ACTIVE ? Boolean.TRUE : null,
                record.state() == MediaCredentialState.OVERLAP ? Boolean.TRUE : null,
                record.agentId(), record.assignmentGeneration(), record.sessionEpoch(), record.observedState(),
                record.observedSessionId(), timestamp(record.observedAt()));
    }

    public Optional<MediaCredentialRecord> find(UUID credentialId) {
        return jdbc.query("SELECT * FROM media_credentials WHERE credential_id = ?", ROW_MAPPER, credentialId)
                .stream().findFirst();
    }

    public Optional<MediaCredentialRecord> findUsable(UUID credentialId, Instant now) {
        return jdbc.query("""
                SELECT * FROM media_credentials
                WHERE credential_id = ? AND state IN ('ACTIVE', 'OVERLAP')
                  AND (expires_at IS NULL OR expires_at > ?)
                  AND (state <> 'OVERLAP' OR retirement_at > ?)
                """, ROW_MAPPER, credentialId, Timestamp.from(now), Timestamp.from(now)).stream().findFirst();
    }

    /** Locks every version for a resource/action, serializing activation and rotation for that scope. */
    public List<MediaCredentialRecord> lockScope(UUID cameraId, MediaCredentialAction action) {
        return jdbc.query("""
                SELECT * FROM media_credentials WHERE camera_id = ? AND action = ?
                ORDER BY generation FOR UPDATE
                """, ROW_MAPPER, cameraId, action.name());
    }

    public List<MediaCredentialRecord> findScope(UUID cameraId, MediaCredentialAction action) {
        return jdbc.query("""
                SELECT * FROM media_credentials WHERE camera_id = ? AND action = ?
                ORDER BY generation DESC
                """, ROW_MAPPER, cameraId, action.name());
    }

    public List<MediaCredentialRecord> findAgentGrants(UUID agentId, UUID cameraId) {
        return jdbc.query("SELECT * FROM media_credentials WHERE agent_id = ? AND camera_id = ? ORDER BY generation DESC",
                ROW_MAPPER, agentId, cameraId);
    }

    public List<MediaCredentialRecord> findOpenAgentGrants() {
        return jdbc.query("SELECT * FROM media_credentials WHERE agent_id IS NOT NULL AND state IN ('PREPARED','ACTIVE','OVERLAP') ORDER BY expires_at",
                ROW_MAPPER);
    }

    public int observeAuthorizedPublisher(UUID connectionId, UUID credentialId, UUID tenantId, UUID agentId,
                                          UUID cameraId, long assignmentGeneration, long sessionEpoch, Instant now) {
        return jdbc.update("""
                INSERT INTO media_credential_sessions
                    (connection_id, credential_id, tenant_id, agent_id, camera_id, assignment_generation,
                     session_epoch, state, created_at, updated_at)
                SELECT ?, credential_id, tenant_id, agent_id, camera_id, assignment_generation, session_epoch,
                       'CONNECTING', ?, ?
                FROM media_credentials
                WHERE credential_id = ? AND tenant_id = ? AND agent_id = ? AND camera_id = ?
                  AND assignment_generation = ? AND session_epoch = ? AND action = 'PUBLISH'
                  AND state = 'ACTIVE' AND expires_at > ?
                ON CONFLICT (connection_id) DO UPDATE SET updated_at = EXCLUDED.updated_at, state = 'CONNECTING'
                WHERE media_credential_sessions.credential_id = EXCLUDED.credential_id
                  AND media_credential_sessions.agent_id = EXCLUDED.agent_id
                  AND media_credential_sessions.session_epoch = EXCLUDED.session_epoch
                  AND media_credential_sessions.assignment_generation = EXCLUDED.assignment_generation
                """, connectionId, Timestamp.from(now), Timestamp.from(now), credentialId, tenantId, agentId,
                cameraId, assignmentGeneration, sessionEpoch, Timestamp.from(now));
    }

    public List<MediaCredentialSession> findAgentSessionsNeedingReconciliation() {
        return jdbc.query("""
                SELECT s.connection_id, s.credential_id, s.tenant_id, s.agent_id, s.camera_id,
                       s.assignment_generation, s.session_epoch, s.rtsp_session_id, s.state
                FROM media_credential_sessions s
                WHERE s.state <> 'CLOSED'
                ORDER BY s.updated_at
                """, (rs, row) -> new MediaCredentialSession(rs.getObject("connection_id", UUID.class),
                rs.getObject("credential_id", UUID.class), rs.getObject("tenant_id", UUID.class),
                rs.getObject("agent_id", UUID.class), rs.getObject("camera_id", UUID.class),
                rs.getLong("assignment_generation"), rs.getLong("session_epoch"),
                rs.getObject("rtsp_session_id", UUID.class), rs.getString("state")));
    }

    public int resolveRtspSession(UUID connectionId, UUID sessionId, Instant now) {
        return jdbc.update("""
                UPDATE media_credential_sessions SET rtsp_session_id = ?, state = 'PUBLISHING', updated_at = ?
                WHERE connection_id = ? AND state <> 'CLOSED'
                """, sessionId, Timestamp.from(now), connectionId);
    }

    public int closeAgentSession(UUID connectionId, Instant now) {
        return jdbc.update("""
                UPDATE media_credential_sessions SET state = 'CLOSED', closed_at = ?, updated_at = ?
                WHERE connection_id = ? AND state <> 'CLOSED'
                """, Timestamp.from(now), Timestamp.from(now), connectionId);
    }

    public List<MediaCredentialSession> findSessionsForCredential(UUID credentialId) {
        return jdbc.query("""
                SELECT connection_id, credential_id, tenant_id, agent_id, camera_id, assignment_generation,
                       session_epoch, rtsp_session_id, state
                FROM media_credential_sessions WHERE credential_id = ? AND state <> 'CLOSED'
                ORDER BY created_at
                """, (rs, row) -> new MediaCredentialSession(rs.getObject("connection_id", UUID.class),
                rs.getObject("credential_id", UUID.class), rs.getObject("tenant_id", UUID.class),
                rs.getObject("agent_id", UUID.class), rs.getObject("camera_id", UUID.class),
                rs.getLong("assignment_generation"), rs.getLong("session_epoch"),
                rs.getObject("rtsp_session_id", UUID.class), rs.getString("state")), credentialId);
    }

    public boolean hasOpenPublisherSessions(UUID cameraId) {
        Integer count = jdbc.queryForObject("""
                SELECT count(*) FROM media_credential_sessions
                WHERE camera_id = ? AND state <> 'CLOSED'
                """, Integer.class, cameraId);
        return count != null && count > 0;
    }

    public int renewAgentLease(UUID credentialId, UUID agentId, UUID cameraId, long assignmentGeneration,
                               long sessionEpoch, Instant now, Instant expiresAt, String actorId) {
        return jdbc.update("""
                UPDATE media_credentials SET expires_at = ?, updated_by = ?, updated_at = ?
                WHERE credential_id = ? AND agent_id = ? AND camera_id = ? AND action = 'PUBLISH'
                  AND assignment_generation = ? AND session_epoch = ? AND state = 'ACTIVE'
                  AND expires_at > ?
                """, Timestamp.from(expiresAt), actorId, Timestamp.from(now), credentialId, agentId,
                cameraId, assignmentGeneration, sessionEpoch, Timestamp.from(now));
    }

    public int observeAgentGrant(UUID credentialId, UUID agentId, UUID cameraId, long assignmentGeneration,
                                 long sessionEpoch, String state, String sessionId, Instant now) {
        return jdbc.update("""
                UPDATE media_credentials SET observed_state = ?, observed_session_id = ?, observed_at = ?, updated_at = ?
                WHERE credential_id = ? AND agent_id = ? AND camera_id = ? AND action = 'PUBLISH'
                  AND assignment_generation = ? AND session_epoch = ? AND state = 'ACTIVE'
                """, state, sessionId, Timestamp.from(now), Timestamp.from(now), credentialId, agentId,
                cameraId, assignmentGeneration, sessionEpoch);
    }

    public int activate(UUID credentialId, Instant now, String actorId) {
        return jdbc.update("""
                UPDATE media_credentials
                SET state = 'ACTIVE', activated_at = ?, active_slot = TRUE, updated_by = ?, updated_at = ?
                WHERE credential_id = ? AND state = 'PREPARED'
                  AND (expires_at IS NULL OR expires_at > ?)
                """, Timestamp.from(now), actorId, Timestamp.from(now), credentialId, Timestamp.from(now));
    }

    public int moveActiveToOverlap(UUID credentialId, Instant now, Instant retirementAt, String actorId) {
        return jdbc.update("""
                UPDATE media_credentials
                SET state = 'OVERLAP', active_slot = NULL, overlap_slot = TRUE,
                    retirement_at = ?, updated_by = ?, updated_at = ?
                WHERE credential_id = ? AND state = 'ACTIVE'
                  AND (expires_at IS NULL OR expires_at > ?)
                """, Timestamp.from(retirementAt), actorId, Timestamp.from(now), credentialId, Timestamp.from(now));
    }

    public int retire(UUID credentialId, Instant now) {
        return jdbc.update("""
                UPDATE media_credentials
                SET state = 'RETIRED', overlap_slot = NULL, retired_at = ?, updated_at = ?
                WHERE credential_id = ? AND state = 'OVERLAP' AND retirement_at <= ?
                """, Timestamp.from(now), Timestamp.from(now), credentialId, Timestamp.from(now));
    }

    public int retireDue(Instant now, String actorId) {
        return jdbc.update("""
                UPDATE media_credentials
                SET state = 'RETIRED', overlap_slot = NULL, retired_at = ?, updated_by = ?, updated_at = ?
                WHERE state = 'OVERLAP' AND retirement_at <= ?
                """, Timestamp.from(now), actorId, Timestamp.from(now), Timestamp.from(now));
    }

    public int retireDue(UUID cameraId, MediaCredentialAction action, Instant now, String actorId) {
        return jdbc.update("""
                UPDATE media_credentials
                SET state = 'RETIRED', overlap_slot = NULL, retired_at = ?, updated_by = ?, updated_at = ?
                WHERE camera_id = ? AND action = ? AND state = 'OVERLAP' AND retirement_at <= ?
                """, Timestamp.from(now), actorId, Timestamp.from(now), cameraId, action.name(), Timestamp.from(now));
    }

    public int expire(UUID credentialId, Instant now, String actorId) {
        return jdbc.update("""
                UPDATE media_credentials
                SET state = 'EXPIRED', active_slot = NULL, overlap_slot = NULL, expired_at = ?, updated_by = ?, updated_at = ?
                WHERE credential_id = ? AND state IN ('PREPARED', 'ACTIVE', 'OVERLAP') AND expires_at <= ?
                """, Timestamp.from(now), actorId, Timestamp.from(now), credentialId, Timestamp.from(now));
    }

    public int expireDue(Instant now, String actorId) {
        return jdbc.update("""
                UPDATE media_credentials
                SET state = 'EXPIRED', active_slot = NULL, overlap_slot = NULL, expired_at = ?, updated_by = ?, updated_at = ?
                WHERE state IN ('PREPARED', 'ACTIVE', 'OVERLAP') AND expires_at <= ?
                """, Timestamp.from(now), actorId, Timestamp.from(now), Timestamp.from(now));
    }

    public int expireDue(UUID cameraId, MediaCredentialAction action, Instant now, String actorId) {
        return jdbc.update("""
                UPDATE media_credentials
                SET state = 'EXPIRED', active_slot = NULL, overlap_slot = NULL, expired_at = ?, updated_by = ?, updated_at = ?
                WHERE camera_id = ? AND action = ? AND state IN ('PREPARED', 'ACTIVE', 'OVERLAP') AND expires_at <= ?
                """, Timestamp.from(now), actorId, Timestamp.from(now), cameraId, action.name(), Timestamp.from(now));
    }

    public int revoke(UUID credentialId, Instant now, String actorId) {
        return jdbc.update("""
                UPDATE media_credentials
                SET state = 'REVOKED', active_slot = NULL, overlap_slot = NULL, revoked_at = ?, updated_by = ?, updated_at = ?
                WHERE credential_id = ? AND state IN ('PREPARED', 'ACTIVE', 'OVERLAP')
                """, Timestamp.from(now), actorId, Timestamp.from(now), credentialId);
    }

    /** Denies the just-activated generation before restoring its predecessor. */
    public int revokeForRollback(UUID credentialId, Instant now, String actorId) {
        return jdbc.update("""
                UPDATE media_credentials
                SET state = 'REVOKED', active_slot = NULL, overlap_slot = NULL,
                    revoked_at = ?, updated_by = ?, updated_at = ?
                WHERE credential_id = ? AND state = 'ACTIVE'
                """, Timestamp.from(now), actorId, Timestamp.from(now), credentialId);
    }

    /** Restores a still-valid overlap generation during a serialized rollback. */
    public int restoreOverlap(UUID credentialId, Instant now, String actorId) {
        return jdbc.update("""
                UPDATE media_credentials
                SET state = 'ACTIVE', active_slot = TRUE, overlap_slot = NULL,
                    retirement_at = NULL, retired_at = NULL, updated_by = ?, updated_at = ?
                WHERE credential_id = ? AND state = 'OVERLAP' AND retirement_at > ?
                  AND (expires_at IS NULL OR expires_at > ?)
                """, actorId, Timestamp.from(now), credentialId, Timestamp.from(now), Timestamp.from(now));
    }

    private static Timestamp timestamp(Instant value) { return value == null ? null : Timestamp.from(value); }
    private static Instant instant(Timestamp value) { return value == null ? null : value.toInstant(); }
    private static Long nullableLong(java.sql.ResultSet rs, String column) throws java.sql.SQLException {
        long value = rs.getLong(column);
        return rs.wasNull() ? null : value;
    }
}
