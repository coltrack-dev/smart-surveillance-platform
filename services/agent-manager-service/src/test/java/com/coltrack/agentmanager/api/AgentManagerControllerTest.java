package com.coltrack.agentmanager.api;

import com.coltrack.agentmanager.service.AgentManagerService;
import com.coltrack.agentmanager.client.StreamMediaCapabilityClient;
import com.coltrack.agentmanager.service.AgentCertificateService;
import com.coltrack.agentmanager.control.AgentControlConnectionRegistry;
import com.coltrack.identity.model.Role;
import com.coltrack.identity.security.TenantAuthorization;
import com.coltrack.identity.security.TenantContext;
import org.junit.jupiter.api.Test;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.server.ResponseStatusException;

import java.time.Instant;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class AgentManagerControllerTest {
    @Test
    void deniedTenantPermissionStopsBeforeServiceAccess() {
        AgentManagerService agents = mock(AgentManagerService.class);
        AgentCertificateService certificates = mock(AgentCertificateService.class);
        AgentControlConnectionRegistry connections = mock(AgentControlConnectionRegistry.class);
        TenantAuthorization authorization = mock(TenantAuthorization.class);
        AgentManagerController controller = new AgentManagerController(agents, certificates, connections, authorization);
        UUID tenantId = UUID.randomUUID();
        Jwt jwt = jwt();
        when(authorization.require(any(), eq(tenantId), eq("agent.read")))
                .thenThrow(new TenantAuthorization.TenantPermissionDeniedException());

        assertThrows(ResponseStatusException.class, () -> controller.list(tenantId, jwt));
        verifyNoInteractions(agents);
    }

    @Test
    void tenantContextFromMembershipScopesAgentList() {
        AgentManagerService agents = mock(AgentManagerService.class);
        AgentCertificateService certificates = mock(AgentCertificateService.class);
        AgentControlConnectionRegistry connections = mock(AgentControlConnectionRegistry.class);
        TenantAuthorization authorization = mock(TenantAuthorization.class);
        AgentManagerController controller = new AgentManagerController(agents, certificates, connections, authorization);
        UUID tenantId = UUID.randomUUID();
        var membership = new TenantContext(tenantId, UUID.randomUUID(), Role.ADMIN);
        when(authorization.require(any(), eq(tenantId), eq("agent.read"))).thenReturn(membership);
        when(agents.list(tenantId)).thenReturn(java.util.List.of());

        assertTrue(controller.list(tenantId, jwt()).isEmpty());
        verify(agents).list(tenantId);
    }

    @Test
    void unassignmentRequestsScopedStreamGrantRevocation() {
        AgentManagerService agents = mock(AgentManagerService.class);
        AgentCertificateService certificates = mock(AgentCertificateService.class);
        AgentControlConnectionRegistry connections = mock(AgentControlConnectionRegistry.class);
        TenantAuthorization authorization = mock(TenantAuthorization.class);
        StreamMediaCapabilityClient media = mock(StreamMediaCapabilityClient.class);
        AgentManagerController controller = new AgentManagerController(agents, certificates, connections, authorization, media);
        UUID tenantId = UUID.randomUUID(), agentId = UUID.randomUUID(), cameraId = UUID.randomUUID();
        var membership = new TenantContext(tenantId, UUID.randomUUID(), Role.ADMIN);
        var snapshot = new AgentManagerService.MediaAssignmentSnapshot(tenantId, agentId, cameraId, 17, 9, false);
        when(authorization.require(any(), eq(tenantId), eq("agent.manage"))).thenReturn(membership);
        when(agents.mediaAssignmentSnapshot(tenantId, agentId, cameraId)).thenReturn(snapshot);

        controller.unassign(agentId, cameraId, tenantId, jwt());

        verify(agents).unassign(tenantId, membership.userId(), agentId, cameraId);
        verify(media).revoke(tenantId, agentId, cameraId, 17, 9);
    }

    private static Jwt jwt() {
        Instant now = Instant.now();
        return Jwt.withTokenValue("synthetic").header("alg", "none").issuer("https://id.example")
                .subject("user-1").issuedAt(now).expiresAt(now.plusSeconds(60)).build();
    }
}
