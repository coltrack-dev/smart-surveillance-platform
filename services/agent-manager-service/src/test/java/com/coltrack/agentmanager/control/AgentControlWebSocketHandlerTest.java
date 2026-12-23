package com.coltrack.agentmanager.control;

import com.coltrack.agentmanager.service.AgentCertificateService;
import com.coltrack.agentmanager.service.AgentCommandOutbox;
import com.coltrack.agentmanager.service.AgentManagerService;
import com.coltrack.agentmanager.client.StreamMediaCapabilityClient;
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

    @Test
    void mediaCapabilityRequestIsBoundToCurrentWebSocketEpochAndReturnsPublishOnlyLease() throws Exception {
        UUID agentId = UUID.randomUUID(), tenantId = UUID.randomUUID(), cameraId = UUID.randomUUID();
        String fingerprint = "ef".repeat(32);
        var context = new AgentControlSessionService.OpenedSession(agentId, tenantId, fingerprint, 21, List.of(), List.of());
        AgentControlSessionService control = mock(AgentControlSessionService.class);
        when(control.open(fingerprint)).thenReturn(context);
        var capability = new StreamMediaCapabilityClient.PublicationCapability(UUID.randomUUID(), "credential-user",
                "synthetic-publish-secret", tenantId + "/" + cameraId, 3, 9, 21, Instant.now().plusSeconds(90));
        when(control.publicationCapability(context, cameraId, 9, false)).thenReturn(capability);
        WebSocketSession socket = socketWithIdentity(agentId, tenantId, fingerprint);
        var sent = new ArrayList<TextMessage>();
        doAnswer(invocation -> { sent.add(invocation.getArgument(0)); return null; }).when(socket).sendMessage(any(TextMessage.class));
        var handler = new AgentControlWebSocketHandler(control, new AgentControlConnectionRegistry(), new ObjectMapper().findAndRegisterModules());
        handler.afterConnectionEstablished(socket);

        handler.handleTextMessage(socket, new TextMessage("{\"protocolVersion\":\"1.0\",\"type\":\"MEDIA_CAPABILITY_REQUEST\",\"sessionEpoch\":21,\"cameraId\":\""
                + cameraId + "\",\"assignmentGeneration\":9}"));

        verify(control).publicationCapability(context, cameraId, 9, false);
        assertTrue(sent.getLast().getPayload().contains("MEDIA_CAPABILITY"));
        assertTrue(sent.getLast().getPayload().contains("synthetic-publish-secret"));
        assertTrue(sent.getLast().getPayload().contains("renewAfterSeconds"));
        verify(socket, never()).close(any(CloseStatus.class));
    }

    @Test
    void pendingOutboxCommandIsDeliveredToAnAlreadyConnectedAgent() throws Exception {
        UUID agentId = UUID.randomUUID(), tenantId = UUID.randomUUID(), cameraId = UUID.randomUUID();
        String fingerprint = "12".repeat(32);
        var context = new AgentControlSessionService.OpenedSession(agentId, tenantId, fingerprint, 31, List.of(), List.of());
        AgentControlSessionService control = mock(AgentControlSessionService.class);
        when(control.open(fingerprint)).thenReturn(context);
        var command = new AgentCommandOutbox.Command(UUID.randomUUID(), cameraId, 14, "START", Instant.now().plusSeconds(60));
        when(control.pendingCommands(context)).thenReturn(List.of(command));
        var registry = new AgentControlConnectionRegistry();
        WebSocketSession socket = socketWithIdentity(agentId, tenantId, fingerprint);
        var sent = new ArrayList<TextMessage>();
        doAnswer(invocation -> { sent.add(invocation.getArgument(0)); return null; }).when(socket).sendMessage(any(TextMessage.class));
        var handler = new AgentControlWebSocketHandler(control, registry, new ObjectMapper().findAndRegisterModules());
        handler.afterConnectionEstablished(socket);

        var connected = registry.current(agentId);
        assertNotNull(connected);
        handler.deliverPending(connected);

        assertEquals(3, sent.size());
        assertTrue(sent.getLast().getPayload().contains("\"type\":\"COMMAND\""));
        assertTrue(sent.getLast().getPayload().contains(command.commandId().toString()));
        verify(control).pendingCommands(context);
        verify(socket, never()).close(any(CloseStatus.class));
    }

    @Test
    void outboxSchedulerScansCurrentConnectionsForPendingCommands() throws Exception {
        var registry = mock(AgentControlConnectionRegistry.class);
        var handler = mock(AgentControlWebSocketHandler.class);
        var connection = new AgentControlConnectionRegistry.Connection(
                new AgentControlSessionService.OpenedSession(UUID.randomUUID(), UUID.randomUUID(), "34".repeat(32),
                        41, List.of(), List.of()), mock(WebSocketSession.class));
        when(registry.activeConnections()).thenReturn(List.of(connection));
        var scheduler = new AgentControlOutboxDeliveryScheduler(registry, handler);

        scheduler.deliverPendingCommands();

        verify(handler).deliverPending(connection);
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
