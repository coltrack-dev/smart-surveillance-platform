package com.coltrack.streamservice.service;

import com.coltrack.streamservice.repository.ViewerSessionRepository;
import com.coltrack.streamservice.metrics.PlaybackTelemetry;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.Map;

/** Bounded, concurrent-safe expiry collection. Expiry stops counting before physical deletion. */
@Component
public class ViewerSessionCleanup {
    private static final Logger log = LoggerFactory.getLogger(ViewerSessionCleanup.class);
    private static final int BATCH_SIZE = 250;
    private final ViewerSessionRepository sessions;
    private final PlaybackTelemetry telemetry;

    public ViewerSessionCleanup(ViewerSessionRepository sessions, PlaybackTelemetry telemetry) {
        this.sessions = sessions;
        this.telemetry = telemetry;
    }

    @Scheduled(fixedDelayString = "${BROADCAST_VIEWER_SESSION_CLEANUP_INTERVAL:60000}")
    @Transactional
    public void deleteExpiredBatch() {
        ViewerSessionRepository.CleanupResult removed = sessions.deleteExpiredBatch(Instant.now(), BATCH_SIZE);
        telemetry.sessionsExpired(removed.expired());
        removed.expiredByEntity().forEach((entity, count) -> telemetry.sessionEvents("terminated",
                PlaybackTelemetry.Reason.SESSION_EXPIRED, entity.tenantId(), entity.cameraId(), count));
        if (removed.expired() + removed.revoked() > 0)
            log.debug("Removed {} expired and {} revoked viewer sessions", removed.expired(), removed.revoked());
    }

    @Scheduled(fixedDelayString = "${streaming.playback.telemetry.refresh-interval:PT15S}", initialDelayString = "PT10S")
    @Transactional(readOnly = true)
    public void refreshAuthorizedSessionMetrics() {
        try {
            Map<PlaybackTelemetry.EntityKey, Long> counts = sessions.countActiveByCamera(
                    Instant.now(), telemetry.maxEntities());
            telemetry.refreshAuthorizedSessions(counts);
            telemetry.cleanupInactiveEntities();
        } catch (RuntimeException unavailable) {
            telemetry.telemetryFailure();
        }
    }
}
