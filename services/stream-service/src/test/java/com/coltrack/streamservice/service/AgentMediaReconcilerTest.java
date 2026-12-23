package com.coltrack.streamservice.service;

import com.coltrack.streamservice.client.AgentManagerMediaAuthorizationClient;
import com.coltrack.streamservice.client.MediaMtxControlClient;
import com.coltrack.streamservice.service.MediaCredentialService;
import com.coltrack.streamservice.media.MediaCredentialSession;
import com.coltrack.streamservice.media.MediaCredentialState;
import org.junit.jupiter.api.Test;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.UUID;

import static org.mockito.Mockito.*;

class AgentMediaReconcilerTest {
    @Test
    void revokedEpochKicksOnlyTheResolvedMediaMtxSessionAndClosesAfterConfirmation() {
        UUID tenant = UUID.randomUUID(), agent = UUID.randomUUID(), camera = UUID.randomUUID();
        UUID credentialId = UUID.randomUUID(), connectionId = UUID.randomUUID(), sessionId = UUID.randomUUID();
        MediaCredentialService credentials = mock(MediaCredentialService.class);
        AgentManagerMediaAuthorizationClient manager = mock(AgentManagerMediaAuthorizationClient.class);
        MediaMtxControlClient mediaMtx = mock(MediaMtxControlClient.class);
        var binding = new MediaCredentialService.AgentCredentialBinding(tenant, agent, camera, credentialId,
                5L, 9L, 2, tenant + "/" + camera, MediaCredentialState.ACTIVE,
                Instant.parse("2026-12-23T00:01:30Z"), connectionId.toString());
        var session = new MediaCredentialSession(connectionId, credentialId, tenant, agent, camera, 5, 9, null, "CONNECTING");
        when(credentials.openAgentBindings()).thenReturn(List.of(binding));
        when(credentials.sessionsNeedingReconciliation()).thenReturn(List.of(session));
        when(credentials.hasCurrentCameraOwner(tenant, camera)).thenReturn(true);
        when(manager.isCurrentAssignment(tenant, agent, camera, 9, 5)).thenReturn(false);
        when(mediaMtx.findConnection(connectionId)).thenReturn(new MediaMtxControlClient.Connection(connectionId,
                "", "", "publish", "TCP", "0", "0", sessionId));
        when(mediaMtx.sessionExists(sessionId)).thenReturn(true, false);
        when(mediaMtx.kickExactSession(sessionId)).thenReturn(true);
        AgentMediaReconciler reconciler = new AgentMediaReconciler(credentials, mediaMtx, manager,
                Clock.fixed(Instant.parse("2026-12-23T00:00:00Z"), ZoneOffset.UTC));

        reconciler.reconcile();

        verify(credentials).fenceAgentGrant(credentialId, "agent-media-reconcile");
        verify(credentials).recordResolvedRtspSession(connectionId, sessionId);
        verify(mediaMtx).kickExactSession(sessionId);
        verify(credentials).recordClosedAgentSession(connectionId);
    }

    @Test
    void temporaryControlApiFailureKeepsRevokedSessionPendingForRetry() {
        UUID tenant = UUID.randomUUID(), agent = UUID.randomUUID(), camera = UUID.randomUUID();
        UUID credentialId = UUID.randomUUID(), connectionId = UUID.randomUUID();
        MediaCredentialService credentials = mock(MediaCredentialService.class);
        AgentManagerMediaAuthorizationClient manager = mock(AgentManagerMediaAuthorizationClient.class);
        MediaMtxControlClient mediaMtx = mock(MediaMtxControlClient.class);
        var session = new MediaCredentialSession(connectionId, credentialId, tenant, agent, camera, 2, 7, null, "CONNECTING");
        when(credentials.openAgentBindings()).thenReturn(List.of());
        when(credentials.sessionsNeedingReconciliation()).thenReturn(List.of(session));
        when(mediaMtx.findConnection(connectionId)).thenThrow(new IllegalStateException("control API unavailable"));
        AgentMediaReconciler reconciler = new AgentMediaReconciler(credentials, mediaMtx, manager,
                Clock.fixed(Instant.now(), ZoneOffset.UTC));

        reconciler.reconcile();

        verify(credentials, never()).recordClosedAgentSession(connectionId);
        verify(mediaMtx, never()).kickExactSession(any());
    }
}
