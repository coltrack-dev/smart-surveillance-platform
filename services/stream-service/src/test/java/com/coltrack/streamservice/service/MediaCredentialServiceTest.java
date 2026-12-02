package com.coltrack.streamservice.service;

import com.coltrack.streamservice.client.CameraClient;
import com.coltrack.streamservice.client.dto.CameraOwnershipDto;
import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaCredentialRecord;
import com.coltrack.streamservice.media.MediaCredentialState;
import com.coltrack.streamservice.repository.MediaCredentialRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

import static com.coltrack.streamservice.service.MediaCredentialCryptoTest.properties;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class MediaCredentialServiceTest {
    private static final Instant NOW = Instant.parse("2026-11-29T12:00:00Z");
    private final UUID cameraId = UUID.randomUUID();
    private final UUID tenantId = UUID.randomUUID();
    private final Clock clock = Clock.fixed(NOW, ZoneOffset.UTC);
    private final MediaCredentialRepository repository = mock(MediaCredentialRepository.class);
    private final CameraClient cameras = mock(CameraClient.class);
    private final MediaCredentialCrypto crypto = new MediaCredentialCrypto(properties());
    private MediaCredentialService service;

    @BeforeEach
    void setUp() {
        service = new MediaCredentialService(repository, cameras, crypto, clock);
        when(cameras.ownership(cameraId)).thenReturn(new CameraOwnershipDto(cameraId, tenantId, "ACTIVE"));
    }

    @Test
    void issueBindsPersistedOwnerCreatesPreparedUniqueSecretAndReturnsCanonicalPath() {
        when(repository.lockScope(cameraId, MediaCredentialAction.PUBLISH)).thenReturn(List.of());
        var issued = service.issue(cameraId, MediaCredentialAction.PUBLISH, NOW.plusSeconds(300), "operator-1");

        assertEquals(tenantId + "/" + cameraId, issued.canonicalPath());
        assertEquals(1, issued.generation());
        assertNotEquals(issued.credentialId().toString(), issued.secret());
        verify(repository).create(argThat(record -> record.tenantId().equals(tenantId)
                && record.cameraId().equals(cameraId) && record.action() == MediaCredentialAction.PUBLISH
                && record.state() == MediaCredentialState.PREPARED && record.secretHash().length == 32
                && !record.toString().contains(issued.secret())));
        assertFalse(issued.toString().contains(issued.secret()));
    }

    @Test
    void issueRejectsUnassignedOrDeletedCameraWithoutWritingCredential() {
        when(cameras.ownership(cameraId)).thenReturn(new CameraOwnershipDto(cameraId, tenantId, "DELETED"));

        assertThrows(MediaCredentialService.MediaCredentialException.class,
                () -> service.issue(cameraId, MediaCredentialAction.READ, null, "operator-1"));
        verify(repository, never()).create(any());
    }

    @Test
    void prepareRotationRequiresOneActiveGenerationAndCreatesOnlyOnePreparedReplacement() {
        var active = record(UUID.randomUUID(), MediaCredentialAction.READ, MediaCredentialState.ACTIVE, 1, NOW, null);
        when(repository.lockScope(cameraId, MediaCredentialAction.READ)).thenReturn(List.of(active));

        var prepared = service.prepareRotation(cameraId, MediaCredentialAction.READ, "operator-rotation");

        assertEquals(2, prepared.generation());
        verify(repository).lockProvisioningScope(cameraId, MediaCredentialAction.READ);
        verify(repository).create(argThat(row -> row.generation() == 2
                && row.state() == MediaCredentialState.PREPARED
                && row.action() == MediaCredentialAction.READ));
    }

    @Test
    void authorizationBindsCredentialToPersistedCameraTenantAndAction() {
        var issued = issueAndActiveRecord(MediaCredentialAction.PUBLISH);
        when(repository.findUsable(issued.credentialId(), NOW)).thenReturn(Optional.of(issued.record()));

        assertTrue(service.authorize(issued.credentialId().toString(), issued.secret(),
                MediaCredentialAction.PUBLISH, issued.record().canonicalPath()));
        assertFalse(service.authorize(issued.credentialId().toString(), issued.secret(),
                MediaCredentialAction.READ, issued.record().canonicalPath()));
        assertFalse(service.authorize(issued.credentialId().toString(), issued.secret(),
                MediaCredentialAction.PUBLISH, UUID.randomUUID() + "/" + cameraId));
        assertFalse(service.authorize(issued.credentialId().toString(), issued.secret(),
                MediaCredentialAction.PUBLISH, "../" + cameraId));
        assertFalse(service.authorize(issued.credentialId().toString(), issued.secret(),
                MediaCredentialAction.PUBLISH, cameraId.toString()));
        assertFalse(service.authorize(issued.credentialId().toString(), issued.secret(),
                MediaCredentialAction.PUBLISH, issued.record().canonicalPath().toUpperCase()));
        assertFalse(service.authorize(issued.credentialId().toString(), "wrong-secret",
                MediaCredentialAction.PUBLISH, issued.record().canonicalPath()));
    }

    @Test
    void ownerChangeExpiredAndRevokedCredentialsCannotAuthorize() {
        var issued = issueAndActiveRecord(MediaCredentialAction.READ);
        when(repository.findUsable(issued.credentialId(), NOW)).thenReturn(Optional.of(issued.record()));
        when(cameras.ownership(cameraId)).thenReturn(new CameraOwnershipDto(cameraId, UUID.randomUUID(), "ACTIVE"));
        assertFalse(service.authorize(issued.credentialId().toString(), issued.secret(),
                MediaCredentialAction.READ, issued.record().canonicalPath()));

        when(cameras.ownership(cameraId)).thenReturn(new CameraOwnershipDto(cameraId, tenantId, "ACTIVE"));
        when(repository.findUsable(issued.credentialId(), NOW)).thenReturn(Optional.empty());
        assertFalse(service.authorize(issued.credentialId().toString(), issued.secret(),
                MediaCredentialAction.READ, issued.record().canonicalPath()));
    }

    @Test
    void legacyCameraOnlyPathUsesPersistedOwnerAndSameCredentialBinding() {
        var issued = issueAndActiveRecord(MediaCredentialAction.READ);
        when(repository.findUsable(issued.credentialId(), NOW)).thenReturn(Optional.of(issued.record()));

        assertTrue(service.authorize(issued.credentialId().toString(), issued.secret(),
                MediaCredentialAction.READ, cameraId.toString()));
        verify(cameras, atLeastOnce()).ownership(cameraId);
    }

    @Test
    void activationMovesPreviousVersionToBoundedOverlapAtomically() {
        UUID oldId = UUID.randomUUID();
        UUID nextId = UUID.randomUUID();
        var old = record(oldId, MediaCredentialAction.PUBLISH, MediaCredentialState.ACTIVE, 1, NOW, null);
        var next = record(nextId, MediaCredentialAction.PUBLISH, MediaCredentialState.PREPARED, 2, null, null);
        when(repository.find(nextId)).thenReturn(Optional.of(next));
        when(repository.lockScope(cameraId, MediaCredentialAction.PUBLISH)).thenReturn(List.of(old, next));
        when(repository.moveActiveToOverlap(oldId, NOW, NOW.plusSeconds(90), "operator-2")).thenReturn(1);
        when(repository.activate(nextId, NOW, "operator-2")).thenReturn(1);

        service.activate(nextId, NOW.plusSeconds(90), "operator-2");

        verify(repository).moveActiveToOverlap(oldId, NOW, NOW.plusSeconds(90), "operator-2");
        verify(repository).activate(nextId, NOW, "operator-2");
    }

    @Test
    void activationRejectsExpiredTargetAndDoesNotActivateIt() {
        UUID id = UUID.randomUUID();
        var expired = record(id, MediaCredentialAction.READ, MediaCredentialState.PREPARED, 1, null, NOW);
        when(repository.find(id)).thenReturn(Optional.of(expired));
        when(repository.lockScope(cameraId, MediaCredentialAction.READ)).thenReturn(List.of(expired));

        assertThrows(MediaCredentialService.MediaCredentialException.class,
                () -> service.activate(id, null, "operator-3"));
        verify(repository, never()).activate(any(), any(), any());
    }

    @Test
    void activationRejectsOverlapBeyondTheConfiguredHardBound() {
        UUID oldId = UUID.randomUUID();
        UUID nextId = UUID.randomUUID();
        var old = record(oldId, MediaCredentialAction.READ, MediaCredentialState.ACTIVE, 1, NOW, null);
        var next = record(nextId, MediaCredentialAction.READ, MediaCredentialState.PREPARED, 2, null, null);
        when(repository.find(nextId)).thenReturn(Optional.of(next));
        when(repository.lockScope(cameraId, MediaCredentialAction.READ)).thenReturn(List.of(old, next));

        assertThrows(MediaCredentialService.MediaCredentialException.class,
                () -> service.activate(nextId, NOW.plus(MediaCredentialService.MAX_ROTATION_OVERLAP).plusSeconds(1), "operator"));
        verify(repository, never()).moveActiveToOverlap(any(), any(), any(), any());
        verify(repository, never()).activate(any(), any(), any());
    }

    @Test
    void rollbackRevokesCurrentGenerationAndRestoresOnlyItsUnexpiredPredecessor() {
        UUID oldId = UUID.randomUUID();
        UUID newId = UUID.randomUUID();
        var old = record(oldId, MediaCredentialAction.PUBLISH, MediaCredentialState.OVERLAP, 1, NOW, null);
        var current = record(newId, MediaCredentialAction.PUBLISH, MediaCredentialState.ACTIVE, 2, NOW, null);
        when(repository.find(oldId)).thenReturn(Optional.of(old));
        when(repository.find(newId)).thenReturn(Optional.of(current));
        when(repository.lockScope(cameraId, MediaCredentialAction.PUBLISH)).thenReturn(List.of(current, old));
        when(repository.revokeForRollback(newId, NOW, "operator")).thenReturn(1);
        when(repository.restoreOverlap(oldId, NOW, "operator")).thenReturn(1);

        service.rollback(newId, oldId, "operator");

        verify(repository).revokeForRollback(newId, NOW, "operator");
        verify(repository).restoreOverlap(oldId, NOW, "operator");
    }

    @Test
    void rollbackRejectsExpiredPreviousGenerationWithoutRevokingCurrent() {
        UUID oldId = UUID.randomUUID();
        UUID newId = UUID.randomUUID();
        var expiredPrevious = new MediaCredentialRecord(oldId, cameraId, tenantId, MediaCredentialAction.PUBLISH, 1,
                new byte[32], new byte[12], new byte[]{1}, MediaCredentialState.OVERLAP, NOW, "test", "test",
                NOW, null, NOW, null, null, null, NOW);
        var current = record(newId, MediaCredentialAction.PUBLISH, MediaCredentialState.ACTIVE, 2, NOW, null);
        when(repository.find(oldId)).thenReturn(Optional.of(expiredPrevious));
        when(repository.find(newId)).thenReturn(Optional.of(current));
        when(repository.lockScope(cameraId, MediaCredentialAction.PUBLISH)).thenReturn(List.of(current, expiredPrevious));

        assertThrows(MediaCredentialService.MediaCredentialException.class,
                () -> service.rollback(newId, oldId, "operator"));
        verify(repository, never()).revokeForRollback(any(), any(), any());
        verify(repository, never()).restoreOverlap(any(), any(), any());
    }

    @Test
    void revokedSecretIsRejectedAndRevocationIsIdempotentlyRecorded() {
        var issued = issueAndActiveRecord(MediaCredentialAction.READ);
        when(repository.find(issued.credentialId())).thenReturn(Optional.of(issued.record()));
        when(repository.revoke(issued.credentialId(), NOW, "operator-4")).thenReturn(1);

        service.revoke(issued.credentialId(), "operator-4");

        verify(repository).revoke(issued.credentialId(), NOW, "operator-4");
    }

    @Test
    void secretIsNotRestoredForDeletedCamera() {
        var issued = issueAndActiveRecord(MediaCredentialAction.READ);
        when(repository.findScope(cameraId, MediaCredentialAction.READ)).thenReturn(List.of(issued.record()));
        when(cameras.ownership(cameraId)).thenReturn(new CameraOwnershipDto(cameraId, tenantId, "DELETED"));

        assertThrows(MediaCredentialService.MediaCredentialException.class,
                () -> service.resolveActive(cameraId, MediaCredentialAction.READ));
    }

    @Test
    void resolveOrCreateReusesTheActiveCredentialForThePersistedCameraAction() {
        IssuedFixture fixture = issueAndActiveRecord(MediaCredentialAction.READ);
        when(repository.findScope(cameraId, MediaCredentialAction.READ)).thenReturn(List.of(fixture.record()));

        var resolved = service.resolveOrCreateActive(cameraId, MediaCredentialAction.READ);

        assertEquals(fixture.credentialId(), resolved.credentialId());
        assertEquals(fixture.secret(), resolved.secret());
        verify(repository).lockProvisioningScope(cameraId, MediaCredentialAction.READ);
        verify(repository, never()).create(any());
    }

    private IssuedFixture issueAndActiveRecord(MediaCredentialAction action) {
        UUID id = UUID.randomUUID();
        var material = crypto.generate(id, cameraId, tenantId, action, 1);
        var record = record(id, action, MediaCredentialState.ACTIVE, 1, NOW, null,
                material.hash(), material.nonce(), material.ciphertext());
        return new IssuedFixture(id, material.secret(), record);
    }

    private MediaCredentialRecord record(UUID id, MediaCredentialAction action, MediaCredentialState state,
                                         int generation, Instant activatedAt, Instant expiresAt) {
        return record(id, action, state, generation, activatedAt, expiresAt, new byte[32], new byte[12], new byte[]{1});
    }

    private MediaCredentialRecord record(UUID id, MediaCredentialAction action, MediaCredentialState state,
                                         int generation, Instant activatedAt, Instant expiresAt,
                                         byte[] hash, byte[] nonce, byte[] ciphertext) {
        Instant retirement = state == MediaCredentialState.OVERLAP ? NOW.plusSeconds(60) : null;
        return new MediaCredentialRecord(id, cameraId, tenantId, action, generation, hash, nonce, ciphertext,
                state, NOW, "test", "test", activatedAt, expiresAt, retirement, null, null, null, NOW);
    }

    private record IssuedFixture(UUID credentialId, String secret, MediaCredentialRecord record) {}
}
