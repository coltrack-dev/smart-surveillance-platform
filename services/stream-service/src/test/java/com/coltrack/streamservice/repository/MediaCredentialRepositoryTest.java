package com.coltrack.streamservice.repository;

import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaCredentialRecord;
import com.coltrack.streamservice.media.MediaCredentialState;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.sql.Timestamp;
import java.time.Instant;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;

class MediaCredentialRepositoryTest {
    private static final Instant NOW = Instant.parse("2026-11-29T12:00:00Z");
    private JdbcTemplate jdbc;
    private MediaCredentialRepository repository;
    private TransactionTemplate transactions;

    @BeforeEach
    void setUp() {
        DriverManagerDataSource dataSource = new DriverManagerDataSource(
                "jdbc:h2:mem:media-credentials;DB_CLOSE_DELAY=-1;MODE=PostgreSQL", "sa", "");
        jdbc = new JdbcTemplate(dataSource);
        jdbc.execute("DROP ALL OBJECTS");
        jdbc.execute("""
                CREATE TABLE media_credentials (
                    credential_id UUID PRIMARY KEY, camera_id UUID NOT NULL, tenant_id UUID NOT NULL,
                    action VARCHAR(16) NOT NULL CHECK (action IN ('PUBLISH', 'READ')),
                    generation INTEGER NOT NULL CHECK (generation > 0),
                    secret_hash BINARY(32) NOT NULL UNIQUE, secret_nonce BINARY(12) NOT NULL,
                    secret_ciphertext VARBINARY NOT NULL,
                    state VARCHAR(16) NOT NULL,
                    created_at TIMESTAMP WITH TIME ZONE NOT NULL, created_by VARCHAR(160) NOT NULL,
                    updated_by VARCHAR(160) NOT NULL, activated_at TIMESTAMP WITH TIME ZONE,
                    expires_at TIMESTAMP WITH TIME ZONE, retirement_at TIMESTAMP WITH TIME ZONE,
                    retired_at TIMESTAMP WITH TIME ZONE, expired_at TIMESTAMP WITH TIME ZONE,
                    revoked_at TIMESTAMP WITH TIME ZONE, updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
                    active_slot BOOLEAN, overlap_slot BOOLEAN,
                    CONSTRAINT ck_media_credential_expiry CHECK (expires_at IS NULL OR expires_at > created_at),
                    CONSTRAINT ck_media_credential_retired_deadline CHECK (state <> 'RETIRED' OR retired_at >= retirement_at),
                    CONSTRAINT ck_media_credential_expired_deadline CHECK (state <> 'EXPIRED' OR expired_at >= expires_at),
                    CONSTRAINT uk_media_credential_scope_generation UNIQUE (camera_id, action, generation),
                    CONSTRAINT uk_media_credential_active_slot UNIQUE (camera_id, action, active_slot),
                    CONSTRAINT uk_media_credential_overlap_slot UNIQUE (camera_id, action, overlap_slot),
                    CONSTRAINT ck_media_credential_state_fields CHECK (
                        (state = 'PREPARED' AND activated_at IS NULL AND active_slot IS NULL AND overlap_slot IS NULL AND retirement_at IS NULL AND retired_at IS NULL AND expired_at IS NULL AND revoked_at IS NULL)
                        OR (state = 'ACTIVE' AND activated_at IS NOT NULL AND active_slot IS TRUE AND overlap_slot IS NULL AND retirement_at IS NULL AND retired_at IS NULL AND expired_at IS NULL AND revoked_at IS NULL)
                        OR (state = 'OVERLAP' AND activated_at IS NOT NULL AND active_slot IS NULL AND overlap_slot IS TRUE AND retirement_at IS NOT NULL AND retired_at IS NULL AND expired_at IS NULL AND revoked_at IS NULL)
                        OR (state = 'RETIRED' AND activated_at IS NOT NULL AND active_slot IS NULL AND overlap_slot IS NULL AND retirement_at IS NOT NULL AND retired_at IS NOT NULL AND expired_at IS NULL AND revoked_at IS NULL)
                        OR (state = 'EXPIRED' AND active_slot IS NULL AND overlap_slot IS NULL AND expires_at IS NOT NULL AND expired_at IS NOT NULL AND retired_at IS NULL AND revoked_at IS NULL)
                        OR (state = 'REVOKED' AND active_slot IS NULL AND overlap_slot IS NULL AND revoked_at IS NOT NULL AND expired_at IS NULL AND retired_at IS NULL)
                    )
                )
                """);
        repository = new MediaCredentialRepository(jdbc);
        transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
    }

    @Test
    void persistsAndReadsOnlySecretVerifierAndEncryptedMaterialWithResourceBinding() {
        MediaCredentialRecord record = record(UUID.randomUUID(), UUID.randomUUID(), UUID.randomUUID(),
                MediaCredentialAction.READ, MediaCredentialState.PREPARED, 1, null, null);

        repository.create(record);
        var stored = repository.find(record.credentialId()).orElseThrow();

        assertEquals(record.cameraId(), stored.cameraId());
        assertEquals(record.tenantId(), stored.tenantId());
        assertEquals(record.canonicalPath(), stored.canonicalPath());
        assertArrayEquals(record.secretHash(), stored.secretHash());
        assertArrayEquals(record.secretCiphertext(), stored.secretCiphertext());
    }

    @Test
    void databaseAllowsOnlyOneActiveCredentialPerCameraAndAction() {
        UUID cameraId = UUID.randomUUID();
        UUID tenantId = UUID.randomUUID();
        repository.create(record(UUID.randomUUID(), cameraId, tenantId, MediaCredentialAction.PUBLISH,
                MediaCredentialState.ACTIVE, 1, NOW, null));

        assertThrows(RuntimeException.class, () -> repository.create(record(UUID.randomUUID(), cameraId, tenantId,
                MediaCredentialAction.PUBLISH, MediaCredentialState.ACTIVE, 2, NOW, null)));
        repository.create(record(UUID.randomUUID(), cameraId, tenantId, MediaCredentialAction.READ,
                MediaCredentialState.ACTIVE, 1, NOW, null));
    }

    @Test
    void databaseLookupRejectsExpiredAndRevokedCredentials() {
        UUID cameraId = UUID.randomUUID();
        UUID tenantId = UUID.randomUUID();
        UUID expiringId = UUID.randomUUID();
        var expiring = new MediaCredentialRecord(expiringId, cameraId, tenantId, MediaCredentialAction.READ, 1,
                hash(expiringId, cameraId), new byte[12], new byte[]{1}, MediaCredentialState.ACTIVE,
                NOW, "test", "test", NOW, NOW.plusSeconds(1), null, null, null, null, NOW);
        repository.create(expiring);
        assertTrue(repository.findUsable(expiringId, NOW).isPresent());
        assertTrue(repository.findUsable(expiringId, NOW.plusSeconds(2)).isEmpty());

        UUID revokedId = UUID.randomUUID();
        var revoked = new MediaCredentialRecord(revokedId, cameraId, tenantId, MediaCredentialAction.PUBLISH, 1,
                hash(revokedId, cameraId), new byte[12], new byte[]{2}, MediaCredentialState.REVOKED,
                NOW, "test", "test", NOW, null, null, null, null, NOW, NOW);
        repository.create(revoked);
        assertTrue(repository.findUsable(revokedId, NOW).isEmpty());
    }

    @Test
    void lifecycleUpdatesRollbackTogetherWhenTransactionFails() {
        UUID cameraId = UUID.randomUUID();
        UUID tenantId = UUID.randomUUID();
        var active = record(UUID.randomUUID(), cameraId, tenantId, MediaCredentialAction.PUBLISH,
                MediaCredentialState.ACTIVE, 1, NOW, null);
        var prepared = record(UUID.randomUUID(), cameraId, tenantId, MediaCredentialAction.PUBLISH,
                MediaCredentialState.PREPARED, 2, null, null);
        repository.create(active);
        repository.create(prepared);

        assertThrows(IllegalStateException.class, () -> transactions.executeWithoutResult(status -> {
            repository.moveActiveToOverlap(active.credentialId(), NOW, NOW.plusSeconds(90), "operator");
            repository.activate(prepared.credentialId(), NOW, "operator");
            throw new IllegalStateException("rollback fixture");
        }));

        assertEquals(MediaCredentialState.ACTIVE, repository.find(active.credentialId()).orElseThrow().state());
        assertEquals(MediaCredentialState.PREPARED, repository.find(prepared.credentialId()).orElseThrow().state());
    }

    @Test
    void invalidLifecycleStateCombinationIsRejectedByDatabase() {
        MediaCredentialRecord invalid = new MediaCredentialRecord(UUID.randomUUID(), UUID.randomUUID(), UUID.randomUUID(),
                MediaCredentialAction.PUBLISH, 1, new byte[32], new byte[12], new byte[]{1},
                MediaCredentialState.ACTIVE, NOW, "test", "test", null, null, null, null, null, null, NOW);

        assertThrows(RuntimeException.class, () -> repository.create(invalid));
    }

    private static MediaCredentialRecord record(UUID credentialId, UUID cameraId, UUID tenantId,
                                                MediaCredentialAction action, MediaCredentialState state,
                                                int generation, Instant activatedAt, Instant expiresAt) {
        byte[] hash = hash(credentialId, cameraId);
        return new MediaCredentialRecord(credentialId, cameraId, tenantId, action, generation,
                hash, new byte[12], new byte[]{1, 2, 3}, state, NOW, "test", "test",
                activatedAt, expiresAt, null, null, null, null, NOW);
    }

    private static byte[] hash(UUID credentialId, UUID cameraId) {
        byte[] bytes = (credentialId + cameraId.toString()).getBytes(java.nio.charset.StandardCharsets.UTF_8);
        return java.util.Arrays.copyOf(bytes, 32);
    }
}
