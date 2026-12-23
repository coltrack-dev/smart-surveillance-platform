package com.coltrack.agentmanager.control;

import org.springframework.stereotype.Component;
import org.springframework.web.socket.CloseStatus;
import org.springframework.web.socket.WebSocketSession;

import java.util.List;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;

@Component
public class AgentControlConnectionRegistry {
    private final ConcurrentHashMap<UUID, Connection> active = new ConcurrentHashMap<>();

    public boolean register(AgentControlSessionService.OpenedSession context, WebSocketSession socket) {
        Connection next = new Connection(context, socket);
        AtomicReference<Connection> previous = new AtomicReference<>();
        AtomicBoolean accepted = new AtomicBoolean();
        active.compute(context.agentId(), (id, current) -> {
            if (current == null || current.context().epoch() < context.epoch()) {
                previous.set(current);
                accepted.set(true);
                return next;
            }
            return current;
        });
        Connection old = previous.get();
        if (old != null) closeQuietly(old.socket(), new CloseStatus(4001, "Newer control session connected"));
        if (!accepted.get()) closeQuietly(socket, CloseStatus.POLICY_VIOLATION);
        return accepted.get();
    }

    public void removeIfCurrent(UUID agentId, WebSocketSession socket) {
        active.computeIfPresent(agentId, (id, current) -> current.socket().getId().equals(socket.getId()) ? null : current);
    }

    public Connection current(UUID agentId) { return active.get(agentId); }

    public List<Connection> activeConnections() { return List.copyOf(active.values()); }

    public void disconnect(UUID agentId, String reason) {
        Connection current = active.remove(agentId);
        if (current != null) closeQuietly(current.socket(), new CloseStatus(4003, bounded(reason)));
    }

    private static void closeQuietly(WebSocketSession session, CloseStatus status) {
        try { if (session.isOpen()) session.close(status); } catch (Exception ignored) { }
    }

    private static String bounded(String reason) {
        if (reason == null || reason.isBlank()) return "Agent disabled";
        return reason.length() > 80 ? reason.substring(0, 80) : reason;
    }

    public record Connection(AgentControlSessionService.OpenedSession context, WebSocketSession socket) {}
}
