package com.coltrack.streamservice.service;

import com.coltrack.streamservice.client.CameraClient;
import com.coltrack.streamservice.client.dto.CameraOwnershipDto;
import com.coltrack.streamservice.media.IssuedMediaCredential;
import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaCredentialRecord;
import com.coltrack.streamservice.media.MediaCredentialState;
import com.coltrack.streamservice.media.MediaCredentialSession;
import com.coltrack.streamservice.repository.MediaCredentialRepository;
import org.springframework.stereotype.Service;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.transaction.annotation.Transactional;

import java.time.Clock;
import java.time.Instant;
import java.time.Duration;
import java.util.List;
import java.util.UUID;
import java.util.Optional;

@Service
public class MediaCredentialService {
    /** 5s Agent reconnect + 30s HLS readiness + 60s margin; never extend beyond five minutes. */
    public static final Duration DEFAULT_ROTATION_OVERLAP = Duration.ofMinutes(2);
    public static final Duration MAX_ROTATION_OVERLAP = Duration.ofMinutes(5);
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

    /** Issues or renews one 90-second publish-only edge capability under the existing credential ledger. */
    @Transactional
    public Optional<AgentPublicationGrant> issueOrRenewAgentPublication(UUID tenantId, UUID agentId, UUID cameraId,
                                                                         long assignmentGeneration, long sessionEpoch) {
        if (tenantId == null || agentId == null || cameraId == null || assignmentGeneration < 1 || sessionEpoch < 0)
            throw new MediaCredentialException();
        CameraOwnershipDto owner = activeOwner(cameraId);
        if (!tenantId.equals(owner.tenantId())) throw new MediaCredentialException();
        credentials.lockProvisioningScope(cameraId, MediaCredentialAction.PUBLISH);
        Instant now = clock.instant();
        credentials.retireDue(cameraId, MediaCredentialAction.PUBLISH, now, "agent-media-reconcile");
        credentials.expireDue(cameraId, MediaCredentialAction.PUBLISH, now, "agent-media-reconcile");
        List<MediaCredentialRecord> scope = credentials.lockScope(cameraId, MediaCredentialAction.PUBLISH);
        MediaCredentialRecord active = scope.stream().filter(row -> row.state() == MediaCredentialState.ACTIVE)
                .findFirst().orElse(null);
        if (active != null) {
            boolean sameBinding = agentId.equals(active.agentId()) && tenantId.equals(active.tenantId())
                    && Long.valueOf(assignmentGeneration).equals(active.assignmentGeneration())
                    && Long.valueOf(sessionEpoch).equals(active.sessionEpoch());
            if (!sameBinding) {
                if (active.agentId() == null) throw new MediaCredentialConflictException();
                credentials.revoke(active.credentialId(), now, "agent-media-fence");
                return Optional.empty();
            }
            Instant leaseEnd = now.plusSeconds(90);
            if (credentials.renewAgentLease(active.credentialId(), agentId, cameraId, assignmentGeneration,
                    sessionEpoch, now, leaseEnd, "agent-media-renew") != 1) throw new MediaCredentialConflictException();
            MediaCredentialRecord renewed = credentials.find(active.credentialId()).orElseThrow(MediaCredentialException::new);
            return Optional.of(new AgentPublicationGrant(issued(renewed, crypto.decrypt(renewed)),
                    assignmentGeneration, sessionEpoch, leaseEnd));
        }
        if (credentials.hasOpenPublisherSessions(cameraId)) return Optional.empty();
        int generation = scope.stream().mapToInt(MediaCredentialRecord::generation).max().orElse(0) + 1;
        UUID id = UUID.randomUUID();
        Instant leaseEnd = now.plusSeconds(90);
        MediaCredentialCrypto.SecretMaterial secret = crypto.generate(id, cameraId, tenantId,
                MediaCredentialAction.PUBLISH, generation);
        MediaCredentialRecord record = new MediaCredentialRecord(id, cameraId, tenantId, MediaCredentialAction.PUBLISH,
                generation, secret.hash(), secret.nonce(), secret.ciphertext(), MediaCredentialState.PREPARED,
                now, "agent-manager", "agent-manager", null, leaseEnd, null, null, null, null, now,
                agentId, assignmentGeneration, sessionEpoch, null, null, null);
        credentials.create(record);
        if (credentials.activate(id, now, "agent-manager") != 1) throw new MediaCredentialConflictException();
        MediaCredentialRecord activeRecord = credentials.find(id).orElseThrow(MediaCredentialException::new);
        return Optional.of(new AgentPublicationGrant(issued(activeRecord, secret.secret()),
                assignmentGeneration, sessionEpoch, leaseEnd));
    }

    @Transactional
    public void revokeAgentPublication(UUID tenantId, UUID agentId, UUID cameraId) {
        if (tenantId == null || agentId == null || cameraId == null) throw new MediaCredentialException();
        credentials.lockProvisioningScope(cameraId, MediaCredentialAction.PUBLISH);
        for (MediaCredentialRecord row : credentials.findAgentGrants(agentId, cameraId)) {
            if (tenantId.equals(row.tenantId()) && row.state() != MediaCredentialState.REVOKED
                    && row.state() != MediaCredentialState.RETIRED && row.state() != MediaCredentialState.EXPIRED) {
                credentials.revoke(row.credentialId(), clock.instant(), "agent-manager-revoke");
            }
        }
    }

    @Transactional
    public boolean observeAgentPublication(UUID tenantId, UUID agentId, UUID cameraId, long assignmentGeneration,
                                          long sessionEpoch, UUID credentialId, String state, String sessionId) {
        if (credentialId == null || !List.of("CONNECTING", "PUBLISHING", "STOPPED", "FAILED").contains(state)
                || (sessionId != null && (sessionId.isBlank() || sessionId.length() > 128))) return false;
        Optional<MediaCredentialRecord> row = credentials.find(credentialId);
        if (row.isEmpty() || !tenantId.equals(row.get().tenantId())) return false;
        return credentials.observeAgentGrant(credentialId, agentId, cameraId, assignmentGeneration,
                sessionEpoch, state, sessionId, clock.instant()) == 1;
    }

    public Optional<AgentCredentialBinding> agentBinding(UUID credentialId) {
        return credentials.find(credentialId).filter(row -> row.agentId() != null)
                .map(row -> new AgentCredentialBinding(row.tenantId(), row.agentId(), row.cameraId(),
                        row.credentialId(), row.assignmentGeneration(), row.sessionEpoch(), row.generation(), row.canonicalPath(),
                        row.state(), row.expiresAt(), row.observedSessionId()));
    }

    public boolean hasCurrentCameraOwner(UUID tenantId, UUID cameraId) {
        try { return tenantId != null && tenantId.equals(activeOwner(cameraId).tenantId()); }
        catch (RuntimeException unavailableOrUnowned) { return false; }
    }

    public List<AgentCredentialBinding> openAgentBindings() {
        return credentials.findOpenAgentGrants().stream().map(row -> new AgentCredentialBinding(row.tenantId(),
                row.agentId(), row.cameraId(), row.credentialId(), row.assignmentGeneration(), row.sessionEpoch(), row.generation(),
                row.canonicalPath(), row.state(), row.expiresAt(), row.observedSessionId())).toList();
    }

    @Transactional
    public boolean recordAuthorizedAgentConnection(UUID credentialId, UUID connectionId) {
        if (connectionId == null) return false;
        MediaCredentialRecord row = credentials.find(credentialId).orElse(null);
        if (row == null || row.agentId() == null || row.action() != MediaCredentialAction.PUBLISH) return false;
        Instant now = clock.instant();
        return credentials.observeAuthorizedPublisher(connectionId, credentialId, row.tenantId(), row.agentId(),
                row.cameraId(), row.assignmentGeneration(), row.sessionEpoch(), now) == 1;
    }

    @Transactional
    public void fenceAgentGrant(UUID credentialId, String reason) {
        MediaCredentialRecord row = credentials.find(credentialId).orElse(null);
        if (row == null || row.agentId() == null || row.state() == MediaCredentialState.REVOKED
                || row.state() == MediaCredentialState.RETIRED || row.state() == MediaCredentialState.EXPIRED) return;
        Instant now = clock.instant();
        if (row.expiresAt() != null && !row.expiresAt().isAfter(now)) credentials.expire(credentialId, now, reason);
        else credentials.revoke(credentialId, now, reason);
    }

    public List<MediaCredentialSession> sessionsForAgentGrant(UUID credentialId) {
        return credentials.findSessionsForCredential(credentialId);
    }

    public boolean hasOpenPublisherSessions(UUID cameraId) {
        return credentials.hasOpenPublisherSessions(cameraId);
    }

    public List<MediaCredentialSession> sessionsNeedingReconciliation() {
        return credentials.findAgentSessionsNeedingReconciliation();
    }

    @Transactional
    public void recordResolvedRtspSession(UUID connectionId, UUID sessionId) {
        credentials.resolveRtspSession(connectionId, sessionId, clock.instant());
    }

    @Transactional
    public void recordClosedAgentSession(UUID connectionId) {
        credentials.closeAgentSession(connectionId, clock.instant());
    }

    /** Prepare exactly one replacement while the current generation remains active. */
    @Transactional
    public IssuedMediaCredential prepareRotation(UUID cameraId, MediaCredentialAction action, String actorId) {
        if (cameraId == null || action == null) throw new MediaCredentialException();
        requireActor(actorId);
        credentials.lockProvisioningScope(cameraId, action);
        Instant now = clock.instant();
        credentials.retireDue(cameraId, action, now, actorId);
        credentials.expireDue(cameraId, action, now, actorId);
        List<MediaCredentialRecord> scope = credentials.lockScope(cameraId, action);
        long active = scope.stream().filter(row -> row.state() == MediaCredentialState.ACTIVE
                && (row.expiresAt() == null || row.expiresAt().isAfter(now))).count();
        boolean pending = scope.stream().anyMatch(row -> row.state() == MediaCredentialState.PREPARED
                || row.state() == MediaCredentialState.OVERLAP);
        if (active != 1 || pending) throw new MediaCredentialConflictException();
        return issue(cameraId, action, null, actorId);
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
            if (active.size() != 1 || overlapUntil == null || !overlapUntil.isAfter(now)
                    || overlapUntil.isAfter(now.plus(MAX_ROTATION_OVERLAP))) {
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

    @Transactional(readOnly = true)
    public boolean isActive(UUID cameraId, MediaCredentialAction action, UUID credentialId) {
        if (cameraId == null || action == null || credentialId == null) return false;
        UUID owner = activeOwner(cameraId).tenantId();
        Instant now = clock.instant();
        return credentials.findScope(cameraId, action).stream().anyMatch(row -> row.credentialId().equals(credentialId)
                && row.state() == MediaCredentialState.ACTIVE && row.tenantId().equals(owner)
                && (row.expiresAt() == null || row.expiresAt().isAfter(now)));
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

    /**
     * Restores a previous generation only while it remains in its bounded overlap.
     * The new generation is revoked in the same transaction; compromised/revoked
     * or expired credentials are never reactivated.
     */
    @Transactional
    public void rollback(UUID activeCredentialId, UUID previousCredentialId, String actorId) {
        requireActor(actorId);
        MediaCredentialRecord current = credentials.find(activeCredentialId)
                .orElseThrow(MediaCredentialException::new);
        MediaCredentialRecord previous = credentials.find(previousCredentialId)
                .orElseThrow(MediaCredentialException::new);
        if (!current.cameraId().equals(previous.cameraId()) || current.action() != previous.action()
                || current.generation() <= previous.generation()) throw new MediaCredentialException();
        List<MediaCredentialRecord> scope = credentials.lockScope(current.cameraId(), current.action());
        Instant now = clock.instant();
        credentials.retireDue(current.cameraId(), current.action(), now, actorId);
        credentials.expireDue(current.cameraId(), current.action(), now, actorId);
        scope = credentials.lockScope(current.cameraId(), current.action());
        MediaCredentialRecord lockedCurrent = scope.stream().filter(row -> row.credentialId().equals(activeCredentialId))
                .findFirst().orElseThrow(MediaCredentialException::new);
        MediaCredentialRecord lockedPrevious = scope.stream().filter(row -> row.credentialId().equals(previousCredentialId))
                .findFirst().orElseThrow(MediaCredentialException::new);
        UUID owner = activeOwner(current.cameraId()).tenantId();
        if (!owner.equals(lockedCurrent.tenantId()) || !owner.equals(lockedPrevious.tenantId())
                || lockedCurrent.state() != MediaCredentialState.ACTIVE
                || lockedPrevious.state() != MediaCredentialState.OVERLAP
                || lockedPrevious.retirementAt() == null || !lockedPrevious.retirementAt().isAfter(now)) {
            throw new MediaCredentialException();
        }
        if (credentials.revokeForRollback(activeCredentialId, now, actorId) != 1
                || credentials.restoreOverlap(previousCredentialId, now, actorId) != 1) {
            throw new MediaCredentialConflictException();
        }
    }

    /** Restart recovery is idempotent: deadlines are enforced in queries and this sweep records them. */
    @Scheduled(fixedDelayString = "${STREAM_MEDIA_CREDENTIAL_SWEEP_INTERVAL:30000}")
    @Transactional
    public void sweepExpiredLifecycle() {
        retireDue("stream-service-rotation-sweeper");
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

    public record AgentPublicationGrant(IssuedMediaCredential credential, long assignmentGeneration,
                                        long sessionEpoch, Instant leaseExpiresAt) {}
    public record AgentCredentialBinding(UUID tenantId, UUID agentId, UUID cameraId, UUID credentialId, Long assignmentGeneration,
                                         Long sessionEpoch, int credentialGeneration, String canonicalPath,
                                         MediaCredentialState state, Instant leaseExpiresAt, String observedSessionId) {}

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
