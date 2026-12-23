package com.coltrack.agentmanager.control;

import com.coltrack.agentmanager.service.AgentCertificateService;
import com.coltrack.agentmanager.service.AgentCommandOutbox;
import com.coltrack.agentmanager.service.AgentManagerService;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.web.socket.CloseStatus;
import org.springframework.web.socket.TextMessage;
import org.springframework.web.socket.WebSocketSession;

import java.time.Instant;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

class AgentControlWebSocketHandlerTest {
    @Test
    void authenticatedConnectionSynchronizesStateAndAcceptsFencedHeartbeat() throws Exception {
        UUID agentId = UUID.randomUUID();
        UUID tenantId = UUID.randomUUID();
        String fingerprint = "ab".repeat(32);
        AgentManagerService.ControlAssignment assignment = new AgentManagerService.ControlAssignment(
                UUID.randomUUID(), "RUNNING", 7, true, Instant.now());
        AgentCommandOutbox.Command command = new AgentCommandOutbox.Command(UUID.randomUUID(), assignment.cameraId(),
                7, "START", Instant.now().plusSeconds(60));
        var context = new AgentControlSessionService.OpenedSession(agentId, tenantId, fingerprint, 9,
                List.of(assignment), List.of(command));
        AgentControlSessionService control = mock(AgentControlSessionService.class);
        AgentControlConnectionRegistry registry = new AgentControlConnectionRegistry();
        when(control.open(fingerprint)).thenReturn(context);
        when(control.heartbeat(context)).thenReturn(true);
        WebSocketSession socket = socketWithIdentity(agentId, tenantId, fingerprint);
        var sent = new ArrayList<TextMessage>();
        doAnswer(invocation -> { sent.add(invocation.getArgument(0)); return null; }).when(socket).sendMessage(any(TextMessage.class));
        var handler = new AgentControlWebSocketHandler(control, registry, new ObjectMapper().findAndRegisterModules());

        handler.afterConnectionEstablished(socket);
        assertEquals(3, sent.size());
        assertTrue(sent.get(0).getPayload().contains("SESSION_ESTABLISHED"));
        assertTrue(sent.get(1).getPayload().contains("DESIRED_STATE_SYNC"));
        assertTrue(sent.get(2).getPayload().contains("COMMAND"));
        handler.handleTextMessage(socket, new TextMessage("{\"protocolVersion\":\"1.0\",\"type\":\"HEARTBEAT\",\"sessionEpoch\":9}"));
        verify(control).heartbeat(context);
        assertTrue(sent.getLast().getPayload().contains("HEARTBEAT_ACK"));
        verify(socket, never()).close(any(CloseStatus.class));
    }

    @Test
    void suppliedIdentityAndStaleEpochAreRejected() throws Exception {
        UUID agentId = UUID.randomUUID();
        UUID tenantId = UUID.randomUUID();
        String fingerprint = "cd".repeat(32);
        var context = new AgentControlSessionService.OpenedSession(agentId, tenantId, fingerprint, 11, List.of(), List.of());
        AgentControlSessionService control = mock(AgentControlSessionService.class);
        when(control.open(fingerprint)).thenReturn(context);
        WebSocketSession socket = socketWithIdentity(agentId, tenantId, fingerprint);
        when(socket.isOpen()).thenReturn(true);
        var handler = new AgentControlWebSocketHandler(control, new AgentControlConnectionRegistry(), new ObjectMapper().findAndRegisterModules());
        handler.afterConnectionEstablished(socket);

        handler.handleTextMessage(socket, new TextMessage("{\"protocolVersion\":\"1.0\",\"type\":\"HEARTBEAT\",\"sessionEpoch\":10}"));
        verify(socket).close(CloseStatus.POLICY_VIOLATION);
        verify(control, never()).heartbeat(any());
    }

    private static WebSocketSession socketWithIdentity(UUID agentId, UUID tenantId, String fingerprint) {
        WebSocketSession socket = mock(WebSocketSession.class);
        Map<String, Object> attributes = new HashMap<>();
        attributes.put(AgentControlHandshakeInterceptor.IDENTITY_ATTRIBUTE,
                new AgentCertificateService.CertificateIdentity(agentId, tenantId, fingerprint, "PENDING_MTLS", Instant.now().plusSeconds(60)));
        when(socket.getAttributes()).thenReturn(attributes);
        when(socket.getId()).thenReturn(UUID.randomUUID().toString());
        when(socket.isOpen()).thenReturn(true);
        return socket;
    }
}
