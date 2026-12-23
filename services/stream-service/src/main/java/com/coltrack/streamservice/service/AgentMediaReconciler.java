package com.coltrack.streamservice.service;

import com.coltrack.streamservice.client.AgentManagerMediaAuthorizationClient;
import com.coltrack.streamservice.client.MediaMtxControlClient;
import com.coltrack.streamservice.media.MediaCredentialSession;
import com.coltrack.streamservice.media.MediaCredentialState;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.time.Clock;
import java.util.HashMap;
import java.util.Map;
import java.util.UUID;

/** Durable 2-second reconciliation for Edge Agent leases and exact MediaMTX RTSP sessions. */
@Component
@ConditionalOnProperty(name = "streaming.media-credentials.mode", havingValue = "scoped")
public class AgentMediaReconciler {
    private final MediaCredentialService credentials;
    private final MediaMtxControlClient mediaMtx;
    private final AgentManagerMediaAuthorizationClient manager;
    private final Clock clock;

    public AgentMediaReconciler(MediaCredentialService credentials, MediaMtxControlClient mediaMtx,
                                AgentManagerMediaAuthorizationClient manager, Clock clock) {
        this.credentials = credentials;
        this.mediaMtx = mediaMtx;
        this.manager = manager;
        this.clock = clock;
    }

    @Scheduled(initialDelayString = "0", fixedDelayString = "${STREAMING_AGENT_MEDIA_RECONCILE_INTERVAL_MS:2000}")
    public void reconcile() {
        Map<UUID, Boolean> current = new HashMap<>();
        for (var binding : credentials.openAgentBindings()) {
            boolean valid = binding.state() == MediaCredentialState.ACTIVE && binding.leaseExpiresAt() != null
                    && binding.leaseExpiresAt().isAfter(clock.instant())
                    && credentials.hasCurrentCameraOwner(binding.tenantId(), binding.cameraId())
                    && manager.isCurrentAssignment(binding.tenantId(), binding.agentId(), binding.cameraId(),
                    binding.sessionEpoch(), binding.assignmentGeneration());
            current.put(binding.credentialId(), valid);
            if (!valid) credentials.fenceAgentGrant(binding.credentialId(), "agent-media-reconcile");
        }

        for (MediaCredentialSession session : credentials.sessionsNeedingReconciliation()) {
            boolean valid = Boolean.TRUE.equals(current.get(session.credentialId()));
            if (valid) {
                try {
                    MediaMtxControlClient.Connection connection = mediaMtx.findConnection(session.connectionId());
                    if (connection == null) {
                        credentials.recordClosedAgentSession(session.connectionId());
                    } else if (connection.session() != null && !connection.session().equals(session.rtspSessionId())) {
                        credentials.recordResolvedRtspSession(session.connectionId(), connection.session());
                    }
                } catch (RuntimeException unavailable) {
                    // Keep the durable observation and retry; no session state is claimed on API failure.
                }
                continue;
            }
            try {
                UUID sessionId = session.rtspSessionId();
                if (sessionId == null) {
                    MediaMtxControlClient.Connection connection = mediaMtx.findConnection(session.connectionId());
                    if (connection == null || connection.session() == null) {
                        credentials.recordClosedAgentSession(session.connectionId());
                        continue;
                    }
                    sessionId = connection.session();
                    credentials.recordResolvedRtspSession(session.connectionId(), sessionId);
                }
                if (!mediaMtx.sessionExists(sessionId) || mediaMtx.kickExactSession(sessionId)) {
                    credentials.recordClosedAgentSession(session.connectionId());
                }
            } catch (RuntimeException unavailable) {
                // Revoked/expired state remains durable; retry exact-session termination next interval.
            }
        }
    }
}
