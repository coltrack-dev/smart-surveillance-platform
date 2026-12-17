package com.coltrack.streamservice.service;

import com.coltrack.identity.model.TenantMembership;
import com.coltrack.identity.quota.TenantQuotaGuard;
import com.coltrack.identity.security.AuthenticatedPrincipal;
import com.coltrack.identity.security.JdbcTenantMembershipResolver;
import com.coltrack.streamservice.config.BroadcastProperties;
import com.coltrack.streamservice.model.Broadcast;
import com.coltrack.streamservice.model.BroadcastVisibility;
import com.coltrack.streamservice.repository.BroadcastRepository;
import com.coltrack.streamservice.repository.ViewerSessionRepository;
import com.coltrack.streamservice.metrics.PlaybackTelemetry;
import com.coltrack.streamservice.metrics.PlaybackDeliveryTracker;
import org.springframework.stereotype.Service;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.transaction.annotation.Transactional;

import java.security.MessageDigest;
import java.time.Instant;
import java.util.Base64;
import java.util.Optional;
import java.util.UUID;

/** Persisted, tenant-scoped logical playback leases. Admission and renewal share the quota transaction lock. */
@Service
public class ViewerSessionService {
    private final BroadcastRepository broadcasts;
    private final ViewerSessionRepository sessions;
    private final TenantQuotaGuard quotas;
    private final JdbcTenantMembershipResolver memberships;
    private final PlaybackTokenService tokens;
    private final BroadcastProperties properties;
    private final PlaybackTelemetry telemetry;
    private final PlaybackDeliveryTracker deliveryTracker;

    @Autowired
    public ViewerSessionService(BroadcastRepository broadcasts, ViewerSessionRepository sessions,
                                TenantQuotaGuard quotas, JdbcTenantMembershipResolver memberships,
                                PlaybackTokenService tokens, BroadcastProperties properties,
                                PlaybackTelemetry telemetry, PlaybackDeliveryTracker deliveryTracker) {
        this.broadcasts = broadcasts;
        this.sessions = sessions;
        this.quotas = quotas;
        this.memberships = memberships;
        this.tokens = tokens;
        this.properties = properties;
        this.telemetry = telemetry;
        this.deliveryTracker = deliveryTracker;
    }

    public ViewerSessionService(BroadcastRepository broadcasts, ViewerSessionRepository sessions,
                                TenantQuotaGuard quotas, JdbcTenantMembershipResolver memberships,
                                PlaybackTokenService tokens, BroadcastProperties properties,
                                PlaybackTelemetry telemetry) {
        this(broadcasts, sessions, quotas, memberships, tokens, properties, telemetry, null);
    }

    public ViewerSessionService(BroadcastRepository broadcasts, ViewerSessionRepository sessions,
                                TenantQuotaGuard quotas, JdbcTenantMembershipResolver memberships,
                                PlaybackTokenService tokens, BroadcastProperties properties) {
        this(broadcasts, sessions, quotas, memberships, tokens, properties,
                new PlaybackTelemetry(new io.micrometer.core.instrument.simple.SimpleMeterRegistry()), null);
    }

    @Transactional
    public Admission admitOrRenew(UUID publicId, String credential, AuthenticatedPrincipal principal,
                                  UUID selectedTenant, Instant now) {
        String operation = "admission";
        String visibility = "unknown";
        try {
            byte[] hash = credentialHash(credential);
            Broadcast initial = broadcasts.findByPublicId(publicId)
                    .orElseThrow(() -> new BroadcastService.BroadcastNotFoundException(publicId));
            UUID tenantId = initial.tenantId();
            if (tenantId == null) throw new BroadcastService.BroadcastNotFoundException(publicId);

            // Lock the authoritative tenant before re-reading desired state or counting active sessions.
            quotas.lock(tenantId);
            Broadcast broadcast = broadcasts.findByPublicId(publicId)
                    .orElseThrow(() -> new BroadcastService.BroadcastNotFoundException(publicId));
            if (!tenantId.equals(broadcast.tenantId())) throw new BroadcastService.BroadcastNotFoundException(publicId);
            if (!broadcast.enabled()) throw new BroadcastService.BroadcastOfflineException();
            visibility = broadcast.visibility().name().toLowerCase(java.util.Locale.ROOT);

            UUID userId = null;
            if (broadcast.visibility() == BroadcastVisibility.PRIVATE) {
                if (principal == null || !tenantId.equals(selectedTenant))
                    throw new BroadcastService.PrivateBroadcastException();
                TenantMembership membership = memberships.findMembership(principal, tenantId)
                        .filter(value -> memberships.hasPermission(principal, tenantId, "playback.view"))
                        .orElseThrow(BroadcastService.PrivateBroadcastException::new);
                userId = membership.userId();
            }

            Optional<ViewerSessionRepository.ViewerSession> existing = sessions.findByCredentialHash(hash);
            UUID sessionId;
            PlaybackTelemetry.Reason operationReason;
            if (existing.isPresent()) {
                ViewerSessionRepository.ViewerSession session = existing.get();
                if (!tenantId.equals(session.tenantId()) || !broadcast.id().equals(session.broadcastId())
                        || !java.util.Objects.equals(userId, session.userId()) || session.revoked()) {
                    throw new SessionCredentialConflictException();
                }
                if (session.expiredAt(now)) {
                    operationReason = PlaybackTelemetry.Reason.EXPIRED_REPLACEMENT;
                    quotas.requireCapacity(tenantId, TenantQuotaGuard.Resource.VIEWER);
                    sessionId = UUID.randomUUID(); // invalidate every grant tied to the expired session id
                    sessions.renew(session.sessionId(), sessionId, now, expiry(now));
                    if (deliveryTracker != null) telemetry.afterCommitAction(
                            () -> deliveryTracker.revokeSession(session.sessionId()));
                } else {
                    operation = "renewal";
                    operationReason = PlaybackTelemetry.Reason.ACTIVE_RENEWAL;
                    quotas.validateViewerAuthority(tenantId);
                    sessionId = session.sessionId();
                    sessions.renew(sessionId, now, expiry(now));
                }
            } else {
                operationReason = PlaybackTelemetry.Reason.CREATED;
                quotas.reserve(tenantId, TenantQuotaGuard.Resource.VIEWER);
                sessionId = UUID.randomUUID();
                sessions.create(sessionId, tenantId, broadcast.id(), userId, hash, now, expiry(now));
            }

            Instant grantExpiry = now.plus(properties.getPlaybackTtl());
            String grant = tokens.issue(broadcast.id(), broadcast.playbackVersion(), grantExpiry,
                    tenantId, userId, sessionId);
            if ("renewal".equals(operation)) telemetry.grantRenewal("success", operationReason);
            else telemetry.sessionAdmission("admitted", visibility, operationReason);
            telemetry.sessionEvent("renewal".equals(operation) ? "renewed" : "started", operationReason,
                    tenantId, broadcast.cameraId());
            telemetry.grantIssued("issued", operationReason);
            return new Admission(sessionId, grantExpiry, grant,
                    "/broadcast-play/" + publicId + "/index.m3u8?token=" + grant);
        } catch (RuntimeException failure) {
            PlaybackTelemetry.Reason reason = safeReason(failure);
            if ("renewal".equals(operation)) telemetry.grantRenewal("failed", reason);
            else telemetry.sessionAdmission("denied", visibility, reason);
            telemetry.grantIssued("denied", reason);
            throw failure;
        }
    }

    public boolean isActive(UUID sessionId, UUID tenantId, UUID broadcastId, UUID userId, Instant now) {
        return sessionId != null && sessions.isActive(sessionId, tenantId, broadcastId, userId, now);
    }

    @Transactional
    public void release(UUID publicId, String credential, Instant now) {
        byte[] hash = credentialHash(credential);
        Broadcast broadcast = broadcasts.findByPublicId(publicId)
                .orElseThrow(() -> new BroadcastService.BroadcastNotFoundException(publicId));
        if (broadcast.tenantId() == null) return;
        quotas.lock(broadcast.tenantId());
        sessions.findByCredentialHash(hash).ifPresent(session -> {
            if (broadcast.tenantId().equals(session.tenantId()) && broadcast.id().equals(session.broadcastId())) {
                boolean revoked = sessions.revoke(session.sessionId(), now);
                telemetry.sessionsRevoked(PlaybackTelemetry.Reason.EXPLICIT_RELEASE, revoked ? 1 : 0);
                if (revoked) {
                    telemetry.sessionEvent("terminated", PlaybackTelemetry.Reason.EXPLICIT_RELEASE,
                            session.tenantId(), broadcast.cameraId());
                    if (deliveryTracker != null) telemetry.afterCommitAction(
                            () -> deliveryTracker.revokeSession(session.sessionId()));
                }
            }
        });
    }

    @Transactional(readOnly = true)
    public TenantQuotaGuard.Usage usage(UUID tenantId) {
        return quotas.viewerUsage(tenantId);
    }

    private Instant expiry(Instant now) { return now.plus(properties.getViewerSessionTtl()); }

    private static PlaybackTelemetry.Reason safeReason(RuntimeException error) {
        if (error instanceof BroadcastService.PrivateBroadcastException) return PlaybackTelemetry.Reason.PRIVATE_POLICY;
        if (error instanceof BroadcastService.BroadcastOfflineException) return PlaybackTelemetry.Reason.BROADCAST_OFFLINE;
        if (error instanceof BroadcastService.BroadcastNotFoundException) return PlaybackTelemetry.Reason.NOT_FOUND;
        if (error instanceof InvalidSessionCredentialException) return PlaybackTelemetry.Reason.INVALID_CREDENTIAL;
        if (error instanceof SessionCredentialConflictException) return PlaybackTelemetry.Reason.SESSION_CONFLICT;
        if (error instanceof TenantQuotaGuard.QuotaExceededException) return PlaybackTelemetry.Reason.QUOTA_EXCEEDED;
        if (error instanceof TenantQuotaGuard.QuotaAuthorityUnavailableException) return PlaybackTelemetry.Reason.QUOTA_UNAVAILABLE;
        return PlaybackTelemetry.Reason.DATABASE_OR_INTERNAL;
    }

    private static byte[] credentialHash(String credential) {
        if (credential == null || credential.length() > 64) throw new InvalidSessionCredentialException();
        try {
            byte[] raw = Base64.getUrlDecoder().decode(credential);
            String canonical = Base64.getUrlEncoder().withoutPadding().encodeToString(raw);
            if (raw.length != 32 || !canonical.equals(credential)) throw new InvalidSessionCredentialException();
            return MessageDigest.getInstance("SHA-256").digest(raw);
        } catch (IllegalArgumentException error) {
            throw new InvalidSessionCredentialException();
        } catch (java.security.NoSuchAlgorithmException error) {
            throw new IllegalStateException("SHA-256 is unavailable", error);
        }
    }

    public record Admission(UUID sessionId, Instant expiresAt, String token, String playlistUrl) {}

    public static class InvalidSessionCredentialException extends RuntimeException {}
    public static class SessionCredentialConflictException extends RuntimeException {}
}
