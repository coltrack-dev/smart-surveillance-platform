package com.coltrack.streamservice.metrics;

import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;

import static org.junit.jupiter.api.Assertions.*;

class PlaybackTelemetryTest {
    @Test
    void recordsRenewalAndRevocationWithBoundedLabelsAndCredentialFreeAudit() {
        Logger logger = (Logger) LoggerFactory.getLogger(PlaybackTelemetry.class);
        ListAppender<ILoggingEvent> appender = new ListAppender<>();
        appender.start();
        logger.addAppender(appender);
        var registry = new SimpleMeterRegistry();
        try {
            var telemetry = new PlaybackTelemetry(registry);
            telemetry.grantRenewal("success", PlaybackTelemetry.Reason.ACTIVE_RENEWAL);
            telemetry.grantRenewal("failed", PlaybackTelemetry.Reason.QUOTA_UNAVAILABLE);
            telemetry.sessionsRevoked(PlaybackTelemetry.Reason.EXPLICIT_RELEASE, 1);

            String output = appender.list.stream().map(ILoggingEvent::getFormattedMessage)
                    .reduce("", (left, right) -> left + "\n" + right);
            assertTrue(output.contains("action=grant_renewal outcome=success"));
            assertTrue(output.contains("action=grant_renewal outcome=failed"));
            assertTrue(output.contains("action=session_revocation outcome=revoked"));
            assertTrue(output.contains("action=grant_revocation outcome=revoked"));
            assertFalse(output.contains("token="));
            assertFalse(output.contains("credential="));
            assertEquals(1, registry.get("playback_grant_renewals")
                    .tag("outcome", "success").counter().count());
            assertEquals(1, registry.get("playback_sessions_revoked")
                    .tag("reason", "explicit_release").counter().count());
            assertEquals(1, registry.get("playback_grant_revocation_events")
                    .tag("reason", "explicit_release").counter().count());
        } finally {
            logger.detachAppender(appender);
            appender.stop();
            registry.close();
        }
    }
}
