package com.coltrack.streamservice.service;

import com.coltrack.streamservice.client.CameraClient;
import com.coltrack.streamservice.client.dto.CameraOwnershipDto;
import com.coltrack.streamservice.media.IssuedMediaCredential;
import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaCredentialRecord;
import com.coltrack.streamservice.media.MediaCredentialState;
import com.coltrack.streamservice.repository.MediaCredentialRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Clock;
import java.time.Instant;
import java.util.List;
import java.util.UUID;

@Service
public class MediaCredentialService {
    private final MediaCredentialRepository credentials;
    private final CameraClient cameras;
    private final MediaCredentialCrypto crypto;
    private final Clock clock;

    public MediaCredentialService(MediaCredentialRepository credentials, CameraClient cameras,
                                  MediaCredentialCrypto crypto, Clock mediaCredentialClock) {
        this.credentials = credentials;
        this.cameras = cameras;
        this.crypto = crypto;
        this.clock = mediaCredentialClock;
    }

    @Transactional
    public IssuedMediaCredential issue(UUID cameraId, MediaCredentialAction action,
                                       Instant expiresAt, String actorId) {
        if (cameraId == null || action == null) throw new MediaCredentialException();
        CameraOwnershipDto owner = activeOwner(cameraId);
        Instant now = clock.instant();
        if (expiresAt != null && !expiresAt.isAfter(now)) throw new MediaCredentialException();
        if (actorId == null || actorId.isBlank() || actorId.length() > 160) throw new MediaCredentialException();

        List<MediaCredentialRecord> scope = credentials.lockScope(cameraId, action);
        int generation = scope.stream().mapToInt(MediaCredentialRecord::generation).max().orElse(0) + 1;
        UUID id = UUID.randomUUID();
        MediaCredentialCrypto.SecretMaterial secret = crypto.generate(id, cameraId, owner.tenantId(), action, generation);
        MediaCredentialRecord record = new MediaCredentialRecord(id, cameraId, owner.tenantId(), action, generation,
                secret.hash(), secret.nonce(), secret.ciphertext(), MediaCredentialState.PREPARED,
                now, actorId, actorId, null, expiresAt, null, null, null, null, now);
        try {
            credentials.create(record);
        } catch (RuntimeException conflict) {
            throw new MediaCredentialConflictException();
        }
        return new IssuedMediaCredential(id, cameraId, owner.tenantId(), action, generation,
                record.canonicalPath(), secret.secret());
    }

    /** Activates the prepared version and atomically moves the former active version into overlap. */
    @Transactional
    public void activate(UUID credentialId, Instant overlapUntil, String actorId) {
        requireActor(actorId);
        MediaCredentialRecord target = credentials.find(credentialId).orElseThrow(MediaCredentialException::new);
        List<MediaCredentialRecord> scope = credentials.lockScope(target.cameraId(), target.action());
        Instant now = clock.instant();
        credentials.retireDue(target.cameraId(), target.action(), now, actorId);
        credentials.expireDue(target.cameraId(), target.action(), now, actorId);
        scope = credentials.lockScope(target.cameraId(), target.action());
        MediaCredentialRecord lockedTarget = scope.stream()
                .filter(record -> record.credentialId().equals(credentialId)).findFirst()
                .orElseThrow(MediaCredentialException::new);
        if (lockedTarget.state() != MediaCredentialState.PREPARED) throw new MediaCredentialException();
        if (!lockedTarget.tenantId().equals(activeOwner(lockedTarget.cameraId()).tenantId())) {
            throw new MediaCredentialException();
        }

        if (lockedTarget.expiresAt() != null && !lockedTarget.expiresAt().isAfter(now)) {
            throw new MediaCredentialException();
        }
        List<MediaCredentialRecord> active = scope.stream()
                .filter(record -> record.state() == MediaCredentialState.ACTIVE).toList();
        boolean hasOverlap = scope.stream().anyMatch(record -> record.state() == MediaCredentialState.OVERLAP
                && record.retirementAt() != null && record.retirementAt().isAfter(now));
        if (hasOverlap) throw new MediaCredentialConflictException();
        if (!active.isEmpty()) {
            if (active.size() != 1 || overlapUntil == null || !overlapUntil.isAfter(now)) {
                throw new MediaCredentialException();
            }
            MediaCredentialRecord previous = active.getFirst();
            if (previous.expiresAt() != null && overlapUntil.isAfter(previous.expiresAt())) {
                throw new MediaCredentialException();
            }
            if (lockedTarget.expiresAt() != null && !lockedTarget.expiresAt().isAfter(now)) {
                throw new MediaCredentialException();
            }
            if (credentials.moveActiveToOverlap(previous.credentialId(), now, overlapUntil, actorId) != 1) {
                throw new MediaCredentialConflictException();
            }
        } else if (overlapUntil != null) {
            throw new MediaCredentialException();
        }
        if (credentials.activate(credentialId, now, actorId) != 1) throw new MediaCredentialConflictException();
    }

    @Transactional(readOnly = true)
    public IssuedMediaCredential resolveActive(UUID cameraId, MediaCredentialAction action) {
        CameraOwnershipDto owner = activeOwner(cameraId);
        Instant now = clock.instant();
        MediaCredentialRecord record = credentials.findScope(cameraId, action).stream()
                .filter(item -> item.state() == MediaCredentialState.ACTIVE
                        && item.tenantId().equals(owner.tenantId())
                        && (item.expiresAt() == null || item.expiresAt().isAfter(now)))
                .findFirst().orElseThrow(MediaCredentialException::new);
        return issued(record, crypto.decrypt(record));
    }

    /** Returns the active credential or creates it once under a database scope lock. */
    @Transactional
    public IssuedMediaCredential resolveOrCreateActive(UUID cameraId, MediaCredentialAction action) {
        if (cameraId == null || action == null) throw new MediaCredentialException();
        credentials.lockProvisioningScope(cameraId, action);
        CameraOwnershipDto owner = activeOwner(cameraId);
        Instant now = clock.instant();
        MediaCredentialRecord active = credentials.findScope(cameraId, action).stream()
                .filter(item -> item.state() == MediaCredentialState.ACTIVE
                        && item.tenantId().equals(owner.tenantId())
                        && (item.expiresAt() == null || item.expiresAt().isAfter(now)))
                .findFirst().orElse(null);
        if (active != null) return issued(active, crypto.decrypt(active));

        IssuedMediaCredential prepared = issue(cameraId, action, null, "stream-service");
        activate(prepared.credentialId(), null, "stream-service");
        return prepared;
    }

    @Transactional(readOnly = true)
    public boolean authorize(String credentialId, String secret, MediaCredentialAction action, String requestedPath) {
        UUID id;
        try { id = UUID.fromString(credentialId); }
        catch (RuntimeException invalid) { return false; }
        if (!id.toString().equals(credentialId)) return false;
        ParsedMediaPath path = parsePath(requestedPath);
        if (path == null || action == null || secret == null) return false;
        if (path.tenantId() == null && action != MediaCredentialAction.READ) return false;
        CameraOwnershipDto owner;
        try { owner = activeOwner(path.cameraId()); }
        catch (RuntimeException unavailableOrUnowned) { return false; }
        if (path.tenantId() != null && !path.tenantId().equals(owner.tenantId())) return false;
        MediaCredentialRecord record = credentials.findUsable(id, clock.instant()).orElse(null);
        if (record == null || !record.cameraId().equals(path.cameraId())
                || !record.tenantId().equals(owner.tenantId()) || record.action() != action) return false;
        return crypto.matches(record, secret);
    }

    @Transactional
    public void retireDue(String actorId) {
        requireActor(actorId);
        Instant now = clock.instant();
        credentials.retireDue(now, actorId);
        credentials.expireDue(now, actorId);
    }

    @Transactional
    public void revoke(UUID credentialId, String actorId) {
        requireActor(actorId);
        MediaCredentialRecord record = credentials.find(credentialId).orElseThrow(MediaCredentialException::new);
        credentials.lockScope(record.cameraId(), record.action());
        MediaCredentialRecord current = credentials.find(credentialId).orElseThrow(MediaCredentialException::new);
        if (current.state() == MediaCredentialState.REVOKED) return;
        if (current.state() == MediaCredentialState.RETIRED || current.state() == MediaCredentialState.EXPIRED) {
            throw new MediaCredentialException();
        }
        if (credentials.revoke(credentialId, clock.instant(), actorId) != 1) throw new MediaCredentialConflictException();
    }

    private CameraOwnershipDto activeOwner(UUID cameraId) {
        CameraOwnershipDto owner = cameras.ownership(cameraId);
        if (owner == null || !cameraId.equals(owner.cameraId()) || owner.tenantId() == null
                || !"ACTIVE".equals(owner.state())) throw new MediaCredentialException();
        return owner;
    }

    private static void requireActor(String actorId) {
        if (actorId == null || actorId.isBlank() || actorId.length() > 160) throw new MediaCredentialException();
    }

    private IssuedMediaCredential issued(MediaCredentialRecord record, String secret) {
        return new IssuedMediaCredential(record.credentialId(), record.cameraId(), record.tenantId(),
                record.action(), record.generation(), record.canonicalPath(), secret);
    }

    static ParsedMediaPath parsePath(String value) {
        if (value == null || value.isBlank() || value.length() > 80 || value.contains("%")
                || value.contains("\\") || value.contains("?") || value.contains("#")) return null;
        String[] parts = value.split("/", -1);
        try {
            if (parts.length == 1) {
                UUID cameraId = UUID.fromString(parts[0]);
                if (!cameraId.toString().equals(parts[0])) return null;
                return new ParsedMediaPath(null, cameraId);
            }
            if (parts.length == 2 && !parts[0].isBlank() && !parts[1].isBlank()) {
                UUID tenantId = UUID.fromString(parts[0]);
                UUID cameraId = UUID.fromString(parts[1]);
                if (!tenantId.toString().equals(parts[0]) || !cameraId.toString().equals(parts[1])) return null;
                return new ParsedMediaPath(tenantId, cameraId);
            }
        } catch (RuntimeException invalid) {
            return null;
        }
        return null;
    }

    record ParsedMediaPath(UUID tenantId, UUID cameraId) {}

    public static class MediaCredentialException extends RuntimeException {
        public MediaCredentialException() { super("Media credential operation rejected"); }
    }
    public static final class MediaCredentialConflictException extends MediaCredentialException {}
}
