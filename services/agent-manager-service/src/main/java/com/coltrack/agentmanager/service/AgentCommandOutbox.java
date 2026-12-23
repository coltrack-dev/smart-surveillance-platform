package com.coltrack.agentmanager.service;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.sql.Timestamp;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.UUID;

@Service
public class AgentCommandOutbox {
    private static final Duration COMMAND_TTL = Duration.ofSeconds(90);
    private final JdbcTemplate jdbc;

    public AgentCommandOutbox(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @Transactional
    public void queueDesired(UUID tenantId, UUID agentId, UUID cameraId, long epoch, long generation, String desiredState) {
        queue(tenantId, agentId, cameraId, epoch, generation, "RUNNING".equals(desiredState) ? "START" : "STOP");
    }

    @Transactional
    public void queueUnassign(UUID tenantId, UUID agentId, UUID cameraId, long epoch, long generation) {
        queue(tenantId, agentId, cameraId, epoch, generation, "UNASSIGN");
    }

    @Transactional
    public List<Command> synchronize(UUID tenantId, UUID agentId, long epoch) {
        jdbc.update("""
                UPDATE agent_manager.agent_commands SET status = 'SUPERSEDED', acknowledged_at = now()
                WHERE tenant_id = ? AND agent_id = ? AND status IN ('PENDING', 'ACCEPTED', 'RUNNING') AND session_epoch <> ?
                """, tenantId, agentId, epoch);
        var assignments = jdbc.query("""
                SELECT camera_id, desired_state, desired_generation, assigned FROM agent_manager.agent_camera_assignments
                WHERE tenant_id = ? AND agent_id = ? ORDER BY camera_id
                """, (rs, row) -> new Assignment(rs.getObject("camera_id", UUID.class), rs.getString("desired_state"),
                rs.getLong("desired_generation"), rs.getBoolean("assigned")), tenantId, agentId);
        assignments.forEach(assignment -> queue(tenantId, agentId, assignment.cameraId(), epoch,
                assignment.generation(), !assignment.assigned() ? "UNASSIGN"
                        : "RUNNING".equals(assignment.desiredState()) ? "START" : "STOP"));
        return pending(tenantId, agentId, epoch);
    }

    @Transactional
    public List<Command> pending(UUID tenantId, UUID agentId, long epoch) {
        jdbc.update("""
                UPDATE agent_manager.agent_commands SET status = 'EXPIRED', acknowledged_at = now()
                WHERE tenant_id = ? AND agent_id = ? AND session_epoch = ? AND status = 'PENDING' AND expires_at <= now()
                """, tenantId, agentId, epoch);
        return jdbc.query("""
                SELECT command_id, camera_id, generation, action, expires_at
                FROM agent_manager.agent_commands
                WHERE tenant_id = ? AND agent_id = ? AND session_epoch = ? AND status = 'PENDING' AND expires_at > now()
                ORDER BY created_at, command_id
                """, (rs, row) -> new Command(rs.getObject("command_id", UUID.class), rs.getObject("camera_id", UUID.class),
                rs.getLong("generation"), rs.getString("action"), rs.getTimestamp("expires_at").toInstant()), tenantId, agentId, epoch);
    }

    @Transactional
    public AckResult acknowledge(UUID tenantId, UUID agentId, long epoch, UUID commandId, long generation, String state, String errorCode) {
        if (!List.of("ACCEPTED", "RUNNING", "COMPLETED", "REJECTED").contains(state)) return AckResult.INVALID;
        if (errorCode != null && !errorCode.matches("[A-Z0-9_]{1,64}")) return AckResult.INVALID;
        int changed = jdbc.update("""
                UPDATE agent_manager.agent_commands SET status = ?, result_code = ?, acknowledged_at = now()
                WHERE tenant_id = ? AND agent_id = ? AND session_epoch = ? AND command_id = ? AND generation = ?
                    AND expires_at > now() AND status IN ('PENDING', 'ACCEPTED', 'RUNNING')
                    AND ((status = 'PENDING' AND ? IN ('ACCEPTED', 'REJECTED'))
                      OR (status = 'ACCEPTED' AND ? IN ('RUNNING', 'COMPLETED', 'REJECTED'))
                      OR (status = 'RUNNING' AND ? IN ('COMPLETED', 'REJECTED')))
                """, state, errorCode, tenantId, agentId, epoch, commandId, generation, state, state, state);
        if (changed == 1) return AckResult.APPLIED;
        String current = jdbc.query("""
                SELECT status FROM agent_manager.agent_commands
                WHERE tenant_id = ? AND agent_id = ? AND session_epoch = ? AND command_id = ? AND generation = ?
                """, rs -> rs.next() ? rs.getString(1) : null, tenantId, agentId, epoch, commandId, generation);
        return state.equals(current) ? AckResult.REPLAY : AckResult.STALE;
    }

    private void queue(UUID tenantId, UUID agentId, UUID cameraId, long epoch, long generation, String action) {
        Instant now = Instant.now();
        String idempotencyKey = agentId + ":" + epoch + ":" + cameraId + ":" + generation;
        jdbc.update("""
                INSERT INTO agent_manager.agent_commands
                    (command_id, tenant_id, agent_id, camera_id, session_epoch, generation, action,
                     idempotency_key, status, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, ?)
                ON CONFLICT (tenant_id, agent_id, camera_id, session_epoch, generation) DO NOTHING
                """, UUID.randomUUID(), tenantId, agentId, cameraId, epoch, generation, action,
                idempotencyKey, Timestamp.from(now), Timestamp.from(now.plus(COMMAND_TTL)));
    }

    public enum AckResult { APPLIED, REPLAY, STALE, INVALID }
    public record Command(UUID commandId, UUID cameraId, long generation, String action, Instant expiresAt) {}
    private record Assignment(UUID cameraId, String desiredState, long generation, boolean assigned) {}
}
