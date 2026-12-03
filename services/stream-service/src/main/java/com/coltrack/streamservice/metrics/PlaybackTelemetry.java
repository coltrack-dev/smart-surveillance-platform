package com.coltrack.streamservice.metrics;

import io.micrometer.core.instrument.MeterRegistry;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

/** Playback audit and metrics use fixed labels and never include viewer credentials or URLs. */
@Component
public class PlaybackTelemetry {
    private static final Logger log = LoggerFactory.getLogger(PlaybackTelemetry.class);
    private final MeterRegistry meters;

    public PlaybackTelemetry(MeterRegistry meters) { this.meters = meters; }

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

    private static void report(boolean immediate, Runnable action) {
        if (immediate) action.run();
        else afterCommit(action);
    }

    public enum Reason {
        CREATED("created"), ACTIVE_RENEWAL("active_renewal"), EXPIRED_REPLACEMENT("expired_replacement"),
        PRIVATE_POLICY("private_policy"), QUOTA_EXCEEDED("quota_exceeded"),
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
