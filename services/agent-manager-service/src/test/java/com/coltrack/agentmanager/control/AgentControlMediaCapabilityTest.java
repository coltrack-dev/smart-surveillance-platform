package com.coltrack.agentmanager.control;

import com.coltrack.agentmanager.client.StreamMediaCapabilityClient;
import com.coltrack.agentmanager.service.AgentCertificateService;
import com.coltrack.agentmanager.service.AgentCommandOutbox;
import com.coltrack.agentmanager.service.AgentManagerService;
import org.junit.jupiter.api.Test;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class AgentControlMediaCapabilityTest {
    @Test
    void capabilityRequestRequiresCurrentAuthenticatedSessionAndAssignment() {
        UUID tenant = UUID.randomUUID(), agent = UUID.randomUUID(), camera = UUID.randomUUID();
        var context = new AgentControlSessionService.OpenedSession(agent, tenant, "fingerprint", 12, List.of(), List.of());
        AgentCertificateService certificates = mock(AgentCertificateService.class);
        AgentManagerService agents = mock(AgentManagerService.class);
        AgentCommandOutbox commands = mock(AgentCommandOutbox.class);
        StreamMediaCapabilityClient media = mock(StreamMediaCapabilityClient.class);
        AgentControlSessionService control = new AgentControlSessionService(certificates, agents, commands, media);
        when(agents.isCurrentAuthenticatedSession(tenant, agent, 12)).thenReturn(true);
        when(agents.isCurrentMediaAssignment(tenant, agent, camera, 12, 5)).thenReturn(true);
        var expected = new StreamMediaCapabilityClient.PublicationCapability(UUID.randomUUID(), "id", "secret",
                tenant + "/" + camera, 2, 5, 12, Instant.now().plusSeconds(90));
        when(media.issue(tenant, agent, camera, 12, 5)).thenReturn(expected);

        assertEquals(expected, control.publicationCapability(context, camera, 5, false));
        verify(media).issue(tenant, agent, camera, 12, 5);

        when(agents.isCurrentMediaAssignment(tenant, agent, camera, 12, 4)).thenReturn(false);
        assertThrows(AgentManagerService.AgentNotFoundException.class,
                () -> control.publicationCapability(context, camera, 4, false));
        verify(media, times(1)).issue(tenant, agent, camera, 12, 5);
    }
}
