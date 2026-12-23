package com.coltrack.streamservice.controller;

import com.coltrack.identity.security.TenantWorkloadJwt;
import com.coltrack.streamservice.client.AgentManagerMediaAuthorizationClient;
import com.coltrack.streamservice.media.IssuedMediaCredential;
import com.coltrack.streamservice.service.MediaCredentialService;
import org.junit.jupiter.api.Test;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.server.ResponseStatusException;

import java.time.Instant;
import java.util.Optional;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class AgentMediaCapabilityControllerTest {
    @Test
    void issuesNoStorePublishCapabilityOnlyForCurrentSignedManagerAssignment() {
        UUID tenant = UUID.randomUUID(), agent = UUID.randomUUID(), camera = UUID.randomUUID(), credentialId = UUID.randomUUID();
        MediaCredentialService credentials = mock(MediaCredentialService.class);
        AgentManagerMediaAuthorizationClient manager = mock(AgentManagerMediaAuthorizationClient.class);
        when(manager.isCurrentAssignment(tenant, agent, camera, 12, 4)).thenReturn(true);
        var issued = new IssuedMediaCredential(credentialId, camera, tenant,
                com.coltrack.streamservice.media.MediaCredentialAction.PUBLISH, 3,
                tenant + "/" + camera, "synthetic-publish-secret");
        when(credentials.issueOrRenewAgentPublication(tenant, agent, camera, 4, 12))
                .thenReturn(Optional.of(new MediaCredentialService.AgentPublicationGrant(issued, 4, 12, Instant.now().plusSeconds(90))));
        var controller = new AgentMediaCapabilityController(credentials, manager);

        var response = controller.issue(assertion(tenant, agent, camera, 12, 4, TenantWorkloadJwt.MEDIA_ISSUE_SCOPE));

        assertEquals(200, response.getStatusCode().value());
        assertEquals("no-store", response.getHeaders().getCacheControl());
        assertEquals(credentialId, response.getBody().credentialId());
        assertEquals("synthetic-publish-secret", response.getBody().password());
        verify(credentials).issueOrRenewAgentPublication(tenant, agent, camera, 4, 12);
    }

    @Test
    void rejectsStaleAssignmentAndWrongOperationScopeBeforeCredentialAccess() {
        UUID tenant = UUID.randomUUID(), agent = UUID.randomUUID(), camera = UUID.randomUUID();
        MediaCredentialService credentials = mock(MediaCredentialService.class);
        AgentManagerMediaAuthorizationClient manager = mock(AgentManagerMediaAuthorizationClient.class);
        when(manager.isCurrentAssignment(tenant, agent, camera, 12, 4)).thenReturn(false);
        var controller = new AgentMediaCapabilityController(credentials, manager);

        assertThrows(ResponseStatusException.class, () -> controller.issue(
                assertion(tenant, agent, camera, 12, 4, TenantWorkloadJwt.MEDIA_ISSUE_SCOPE)));
        assertThrows(ResponseStatusException.class, () -> controller.issue(
                assertion(tenant, agent, camera, 12, 4, TenantWorkloadJwt.MEDIA_REVOKE_SCOPE)));
        verifyNoInteractions(credentials);
    }

    private static Jwt assertion(UUID tenant, UUID agent, UUID camera, long epoch, long generation, String scope) {
        return Jwt.withTokenValue("synthetic-token").header("alg", "HS256").issuer(TenantWorkloadJwt.AGENT_MANAGER_ISSUER)
                .audience(java.util.List.of(TenantWorkloadJwt.STREAM_SERVICE_MEDIA_AUDIENCE))
                .subject(agent.toString()).issuedAt(Instant.now()).expiresAt(Instant.now().plusSeconds(30))
                .claim(TenantWorkloadJwt.TENANT_CLAIM, tenant.toString())
                .claim(TenantWorkloadJwt.MEDIA_AGENT_ID_CLAIM, agent.toString())
                .claim(TenantWorkloadJwt.MEDIA_CAMERA_ID_CLAIM, camera.toString())
                .claim(TenantWorkloadJwt.MEDIA_SESSION_EPOCH_CLAIM, epoch)
                .claim(TenantWorkloadJwt.MEDIA_ASSIGNMENT_GENERATION_CLAIM, generation)
                .claim(TenantWorkloadJwt.MEDIA_SCOPE_CLAIM, scope).build();
    }
}
