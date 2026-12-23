package com.coltrack.agentmanager.control;

import com.coltrack.agentmanager.service.AgentCommandOutbox;
import com.coltrack.agentmanager.service.AgentCertificateService;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.stereotype.Component;
import org.springframework.web.socket.CloseStatus;
import org.springframework.web.socket.TextMessage;
import org.springframework.web.socket.WebSocketSession;
import org.springframework.web.socket.handler.TextWebSocketHandler;

import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.springframework.web.client.HttpClientErrorException;

@Component
public class AgentControlWebSocketHandler extends TextWebSocketHandler {
    private static final String CONTEXT_ATTRIBUTE = AgentControlWebSocketHandler.class.getName() + ".session";
    private static final String PROTOCOL_VERSION = "1.0";
    private final AgentControlSessionService control;
    private final AgentControlConnectionRegistry connections;
    private final ObjectMapper mapper;

    public AgentControlWebSocketHandler(AgentControlSessionService control, AgentControlConnectionRegistry connections,
                                       ObjectMapper mapper) {
        this.control = control;
        this.connections = connections;
        this.mapper = mapper;
    }

    @Override
    public void afterConnectionEstablished(WebSocketSession socket) throws Exception {
        Object verified = socket.getAttributes().get(AgentControlHandshakeInterceptor.IDENTITY_ATTRIBUTE);
        if (!(verified instanceof AgentCertificateService.CertificateIdentity identity)) {
            socket.close(CloseStatus.NOT_ACCEPTABLE);
            return;
        }
        try {
            AgentControlSessionService.OpenedSession context = control.open(identity.certificateFingerprint());
            socket.getAttributes().put(CONTEXT_ATTRIBUTE, context);
            if (!connections.register(context, socket)) {
                control.close(context);
                return;
            }
            send(socket, Map.of("protocolVersion", PROTOCOL_VERSION, "type", "SESSION_ESTABLISHED",
                    "agentId", context.agentId(), "tenantId", context.tenantId(), "sessionEpoch", context.epoch()));
            send(socket, Map.of("protocolVersion", PROTOCOL_VERSION, "type", "DESIRED_STATE_SYNC",
                    "sessionEpoch", context.epoch(), "assignments", context.desired()));
            for (AgentCommandOutbox.Command command : context.pendingCommands()) sendCommand(socket, context, command);
        } catch (Exception rejected) {
            if (socket.isOpen()) socket.close(CloseStatus.POLICY_VIOLATION);
        }
    }

    @Override
    protected void handleTextMessage(WebSocketSession socket, TextMessage text) throws Exception {
        AgentControlSessionService.OpenedSession context = context(socket);
        if (context == null || !socket.isOpen()) return;
        try {
            JsonNode message = mapper.readTree(text.getPayload());
            if (message == null || message.size() > 16 || !PROTOCOL_VERSION.equals(text(message, "protocolVersion"))
                    || message.has("tenantId") || message.has("agentId") || number(message, "sessionEpoch") != context.epoch()) {
                socket.close(CloseStatus.POLICY_VIOLATION);
                return;
            }
            String type = text(message, "type");
            switch (type) {
                case "HEARTBEAT" -> {
                    if (!control.heartbeat(context)) { socket.close(CloseStatus.POLICY_VIOLATION); return; }
                    send(socket, Map.of("protocolVersion", PROTOCOL_VERSION, "type", "HEARTBEAT_ACK",
                            "sessionEpoch", context.epoch(), "serverTime", Instant.now()));
                }
                case "COMMAND_ACK" -> acknowledge(socket, context, message);
                case "CERTIFICATE_RENEW" -> renew(socket, context);
                case "MEDIA_CAPABILITY_REQUEST" -> mediaCapability(socket, context, message, false);
                case "MEDIA_LEASE_RENEW" -> mediaCapability(socket, context, message, true);
                case "MEDIA_CAPABILITY_REVOKE" -> revokeMedia(socket, context, message);
                case "PUBLICATION_STATE" -> reportPublication(socket, context, message);
                default -> socket.close(CloseStatus.POLICY_VIOLATION);
            }
        } catch (Exception malformedOrStale) {
            if (socket.isOpen()) socket.close(CloseStatus.POLICY_VIOLATION);
        }
    }

    @Override
    public void afterConnectionClosed(WebSocketSession socket, CloseStatus status) {
        AgentControlSessionService.OpenedSession context = context(socket);
        if (context != null) {
            connections.removeIfCurrent(context.agentId(), socket);
            control.close(context);
        }
    }

    public void deliverPending(AgentControlConnectionRegistry.Connection connection) throws Exception {
        WebSocketSession socket = connection.socket();
        AgentControlSessionService.OpenedSession context = connection.context();
        if (!socket.isOpen() || connections.current(context.agentId()) != connection) return;
        for (AgentCommandOutbox.Command command : control.pendingCommands(context)) {
            if (!socket.isOpen() || connections.current(context.agentId()) != connection) return;
            sendCommand(socket, context, command);
        }
    }

    private void acknowledge(WebSocketSession socket, AgentControlSessionService.OpenedSession context, JsonNode message) throws Exception {
        UUID commandId = UUID.fromString(text(message, "commandId"));
        long generation = number(message, "generation");
        String state = text(message, "state");
        String errorCode = optionalText(message, "errorCode");
        AgentCommandOutbox.AckResult result = control.acknowledge(context, commandId, generation, state, errorCode);
        if (result == AgentCommandOutbox.AckResult.INVALID || result == AgentCommandOutbox.AckResult.STALE) {
            socket.close(CloseStatus.POLICY_VIOLATION);
            return;
        }
        send(socket, Map.of("protocolVersion", PROTOCOL_VERSION, "type", "COMMAND_ACKNOWLEDGED",
                "commandId", commandId, "result", result.name()));
    }

    private void renew(WebSocketSession socket, AgentControlSessionService.OpenedSession context) throws Exception {
        var renewed = control.renewCertificate(context);
        var certificate = renewed.certificate();
        send(socket, Map.of("protocolVersion", PROTOCOL_VERSION, "type", "CERTIFICATE_RENEWED",
                "certificatePem", certificate.certificatePem(), "serialNumber", certificate.serialNumber(),
                "fingerprint", certificate.fingerprint(), "expiresAt", certificate.expiresAt()));
        socket.close(new CloseStatus(4002, "Install renewed client certificate and reconnect"));
    }

    private void mediaCapability(WebSocketSession socket, AgentControlSessionService.OpenedSession context,
                                 JsonNode message, boolean renewal) throws Exception {
        UUID cameraId = UUID.fromString(text(message, "cameraId"));
        long generation = number(message, "assignmentGeneration");
        try {
            var capability = control.publicationCapability(context, cameraId, generation, renewal);
            send(socket, Map.ofEntries(Map.entry("protocolVersion", PROTOCOL_VERSION), Map.entry("type", "MEDIA_CAPABILITY"),
                    Map.entry("sessionEpoch", context.epoch()), Map.entry("cameraId", cameraId),
                    Map.entry("assignmentGeneration", capability.assignmentGeneration()),
                    Map.entry("credentialGeneration", capability.credentialGeneration()),
                    Map.entry("credentialId", capability.credentialId()), Map.entry("username", capability.username()),
                    Map.entry("password", capability.password()), Map.entry("canonicalPath", capability.canonicalPath()),
                    Map.entry("leaseExpiresAt", capability.leaseExpiresAt()), Map.entry("renewAfterSeconds", 30)));
        } catch (HttpClientErrorException.Conflict pendingReconciliation) {
            send(socket, Map.of("protocolVersion", PROTOCOL_VERSION, "type", "MEDIA_CAPABILITY_PENDING",
                    "sessionEpoch", context.epoch(), "cameraId", cameraId, "assignmentGeneration", generation,
                    "retryAfterSeconds", 2));
        }
    }

    private void revokeMedia(WebSocketSession socket, AgentControlSessionService.OpenedSession context,
                             JsonNode message) throws Exception {
        UUID cameraId = UUID.fromString(text(message, "cameraId"));
        long generation = number(message, "assignmentGeneration");
        control.revokePublication(context, cameraId, generation);
        send(socket, Map.of("protocolVersion", PROTOCOL_VERSION, "type", "MEDIA_CAPABILITY_REVOKED",
                "sessionEpoch", context.epoch(), "cameraId", cameraId, "assignmentGeneration", generation));
    }

    private void reportPublication(WebSocketSession socket, AgentControlSessionService.OpenedSession context,
                                   JsonNode message) throws Exception {
        UUID cameraId = UUID.fromString(text(message, "cameraId"));
        long generation = number(message, "assignmentGeneration");
        UUID credentialId = UUID.fromString(text(message, "credentialId"));
        String state = text(message, "state");
        String sessionId = optionalText(message, "mediaSessionId");
        control.reportPublication(context, cameraId, generation, credentialId, state, sessionId);
        send(socket, Map.of("protocolVersion", PROTOCOL_VERSION, "type", "PUBLICATION_STATE_ACK",
                "sessionEpoch", context.epoch(), "cameraId", cameraId, "assignmentGeneration", generation,
                "credentialId", credentialId));
    }

    private AgentControlSessionService.OpenedSession context(WebSocketSession socket) {
        Object value = socket.getAttributes().get(CONTEXT_ATTRIBUTE);
        return value instanceof AgentControlSessionService.OpenedSession context ? context : null;
    }

    private void sendCommand(WebSocketSession socket, AgentControlSessionService.OpenedSession context,
                             AgentCommandOutbox.Command command) throws Exception {
        send(socket, Map.of("protocolVersion", PROTOCOL_VERSION, "type", "COMMAND", "sessionEpoch", context.epoch(),
                "commandId", command.commandId(), "cameraId", command.cameraId(), "generation", command.generation(),
                "action", command.action(), "expiresAt", command.expiresAt()));
    }

    private void send(WebSocketSession socket, Object body) throws Exception {
        synchronized (socket) {
            if (socket.isOpen()) socket.sendMessage(new TextMessage(mapper.writeValueAsString(body)));
        }
    }

    private static String text(JsonNode message, String field) {
        JsonNode node = message.get(field);
        if (node == null || !node.isTextual() || node.textValue().length() > 256) throw new IllegalArgumentException("Invalid protocol field");
        return node.textValue();
    }

    private static String optionalText(JsonNode message, String field) {
        JsonNode node = message.get(field);
        if (node == null || node.isNull()) return null;
        if (!node.isTextual() || node.textValue().length() > 64) throw new IllegalArgumentException("Invalid protocol field");
        return node.textValue();
    }

    private static long number(JsonNode message, String field) {
        JsonNode node = message.get(field);
        if (node == null || !node.canConvertToLong() || node.longValue() < 0) throw new IllegalArgumentException("Invalid protocol field");
        return node.longValue();
    }
}
