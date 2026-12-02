package com.coltrack.streamservice.repository;

import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaCredentialRecord;
import com.coltrack.streamservice.media.MediaCredentialState;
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
            instant(rs.getTimestamp("expired_at")), instant(rs.getTimestamp("revoked_at")), rs.getTimestamp("updated_at").toInstant());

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
                     retirement_at, retired_at, expired_at, revoked_at, updated_at, active_slot, overlap_slot)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, record.credentialId(), record.cameraId(), record.tenantId(), record.action().name(),
                record.generation(), record.secretHash(), record.secretNonce(), record.secretCiphertext(),
                record.state().name(), Timestamp.from(record.createdAt()), record.createdBy(), record.updatedBy(),
                timestamp(record.activatedAt()), timestamp(record.expiresAt()), timestamp(record.retirementAt()),
                timestamp(record.retiredAt()), timestamp(record.expiredAt()), timestamp(record.revokedAt()), Timestamp.from(record.updatedAt()),
                record.state() == MediaCredentialState.ACTIVE ? Boolean.TRUE : null,
                record.state() == MediaCredentialState.OVERLAP ? Boolean.TRUE : null);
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
}
