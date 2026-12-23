package com.coltrack.agentmanager.service;

import com.coltrack.agentmanager.camera.CameraOwnershipClient;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.EmptyResultDataAccessException;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.KeyFactory;
import java.security.Signature;
import java.security.spec.X509EncodedKeySpec;
import java.security.SecureRandom;
import java.time.Duration;
import java.time.Instant;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.UUID;

@Service
public class AgentManagerService {
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final Duration HEARTBEAT_FRESHNESS = Duration.ofSeconds(45);
    private final JdbcTemplate jdbc;
    private final CameraOwnershipClient cameras;
    private final AgentCertificateService certificates;
    private final EnrollmentRateLimiter rateLimiter;
    private final AgentCommandOutbox outbox;
    private final Duration enrollmentTtl;

    public AgentManagerService(JdbcTemplate jdbc, CameraOwnershipClient cameras, AgentCertificateService certificates,
                               EnrollmentRateLimiter rateLimiter,
                               AgentCommandOutbox outbox,
                               @Value("${agent-manager.enrollment-ttl:PT15M}") Duration enrollmentTtl) {
        if (enrollmentTtl.isNegative() || enrollmentTtl.isZero() || enrollmentTtl.compareTo(Duration.ofMinutes(15)) > 0)
            throw new IllegalArgumentException("Enrollment TTL must be between zero and 15 minutes");
        this.jdbc = jdbc;
        this.cameras = cameras;
        this.certificates = certificates;
        this.rateLimiter = rateLimiter;
        this.outbox = outbox;
        this.enrollmentTtl = enrollmentTtl;
    }

    @Transactional
    public EnrollmentCreated createEnrollment(UUID tenantId, UUID actorId, String name) {
        rateLimiter.consume("enrollment-create", actorId.toString(), 5);
        requireName(name);
        byte[] raw = new byte[32];
        RANDOM.nextBytes(raw);
        String credential = Base64.getUrlEncoder().withoutPadding().encodeToString(raw);
        UUID id = UUID.randomUUID();
        Instant now = Instant.now();
        jdbc.update("""
                INSERT INTO agent_manager.enrollments (id, tenant_id, agent_name, token_hash, expires_at, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """, id, tenantId, name.trim(), digest(credential), java.sql.Timestamp.from(now.plus(enrollmentTtl)), actorId, java.sql.Timestamp.from(now));
        audit(tenantId, null, "ENROLLMENT_CREATED", actorId, Map.of("enrollmentId", id.toString()));
        return new EnrollmentCreated(id, credential, now.plus(enrollmentTtl));
    }

    @Transactional
    public EnrollmentRedeemed redeemEnrollment(String credential, String encodedPublicKey, String encodedProof, String requesterAddress) {
        rateLimiter.consume("enrollment-redeem", requesterAddress, 10);
        if (credential == null || credential.length() < 40 || credential.length() > 128)
            throw new InvalidEnrollmentException();
        byte[] publicKeyBytes;
        byte[] proofBytes;
        try {
            publicKeyBytes = Base64.getUrlDecoder().decode(encodedPublicKey);
            proofBytes = Base64.getUrlDecoder().decode(encodedProof);
        } catch (RuntimeException invalidEncoding) {
            throw new InvalidEnrollmentException();
        }
        if (publicKeyBytes.length > 1024 || proofBytes.length > 256) throw new InvalidEnrollmentException();
        String publicKey = Base64.getUrlEncoder().withoutPadding().encodeToString(publicKeyBytes);
        String keyFingerprint = digest(publicKey);
        verifyProof(credential, keyFingerprint, publicKeyBytes, proofBytes);
        Map<String, Object> enrollment;
        try {
            enrollment = jdbc.queryForMap("""
                    SELECT id, tenant_id, agent_name, expires_at, consumed_at
                    FROM agent_manager.enrollments WHERE token_hash = ? FOR UPDATE
                    """, digest(credential));
        } catch (EmptyResultDataAccessException missing) {
            throw new InvalidEnrollmentException();
        }
        Instant now = Instant.now();
        Instant expiry = asInstant(enrollment.get("expires_at"));
        if (enrollment.get("consumed_at") != null || !expiry.isAfter(now)) throw new InvalidEnrollmentException();
        UUID enrollmentId = (UUID) enrollment.get("id");
        UUID tenantId = (UUID) enrollment.get("tenant_id");
        UUID agentId = UUID.randomUUID();
        String agentName = (String) enrollment.get("agent_name");
        jdbc.update("UPDATE agent_manager.enrollments SET consumed_at = ? WHERE id = ? AND consumed_at IS NULL", java.sql.Timestamp.from(now), enrollmentId);
        jdbc.update("""
                INSERT INTO agent_manager.agents (id, tenant_id, name, lifecycle_state, enrollment_public_key,
                    enrollment_key_fingerprint, created_at, updated_at)
                VALUES (?, ?, ?, 'PENDING_MTLS', ?, ?, ?, ?)
                """, agentId, tenantId, agentName, publicKey, keyFingerprint,
                java.sql.Timestamp.from(now), java.sql.Timestamp.from(now));
        var certificate = certificates.issueForAgent(tenantId, agentId, publicKey);
        audit(tenantId, agentId, "AGENT_ENROLLED_PENDING_MTLS", null, Map.of("enrollmentId", enrollmentId.toString()));
        return new EnrollmentRedeemed(agentId, tenantId, agentName, "PENDING_MTLS", keyFingerprint, certificate);
    }

    public List<AgentView> list(UUID tenantId) {
        return jdbc.query("""
                SELECT id, tenant_id, name, lifecycle_state, control_session_epoch, last_heartbeat_at
                FROM agent_manager.agents WHERE tenant_id = ? ORDER BY created_at DESC
                """, (rs, row) -> agentView(rs.getObject("id", UUID.class), rs.getObject("tenant_id", UUID.class),
                rs.getString("name"), rs.getString("lifecycle_state"), rs.getLong("control_session_epoch"),
                rs.getTimestamp("last_heartbeat_at") == null ? null : rs.getTimestamp("last_heartbeat_at").toInstant()), tenantId);
    }

    public AgentView get(UUID tenantId, UUID agentId) {
        try {
            return jdbc.queryForObject("""
                    SELECT id, tenant_id, name, lifecycle_state, control_session_epoch, last_heartbeat_at
                    FROM agent_manager.agents WHERE tenant_id = ? AND id = ?
                    """, (rs, row) -> agentView(rs.getObject("id", UUID.class), rs.getObject("tenant_id", UUID.class),
                    rs.getString("name"), rs.getString("lifecycle_state"), rs.getLong("control_session_epoch"),
                    rs.getTimestamp("last_heartbeat_at") == null ? null : rs.getTimestamp("last_heartbeat_at").toInstant()), tenantId, agentId);
        } catch (EmptyResultDataAccessException missing) {
            throw new AgentNotFoundException();
        }
    }

    /** Checks the current server-owned Agent session and assignment for Stream Service workload requests. */
    public boolean isCurrentMediaAssignment(UUID tenantId, UUID agentId, UUID cameraId,
                                            long sessionEpoch, long assignmentGeneration) {
        if (tenantId == null || agentId == null || cameraId == null || sessionEpoch < 0 || assignmentGeneration < 1)
            return false;
        Integer matches = jdbc.queryForObject("""
                SELECT count(*)
                FROM agent_manager.agents a
                JOIN agent_manager.agent_camera_assignments c
                  ON c.tenant_id = a.tenant_id AND c.agent_id = a.id
                WHERE a.tenant_id = ? AND a.id = ? AND a.lifecycle_state = 'ACTIVE'
                  AND a.control_session_epoch = ? AND a.connected_at IS NOT NULL
                  AND a.last_heartbeat_at > now() - INTERVAL '45 seconds' AND c.camera_id = ?
                  AND c.assigned = TRUE AND c.desired_generation = ?
                """, Integer.class, tenantId, agentId, sessionEpoch, cameraId, assignmentGeneration);
        return matches != null && matches == 1;
    }

    public MediaAssignmentSnapshot mediaAssignmentSnapshot(UUID tenantId, UUID agentId, UUID cameraId) {
        try {
            Map<String, Object> row = jdbc.queryForMap("""
                    SELECT a.control_session_epoch, c.desired_generation, c.assigned
                    FROM agent_manager.agents a
                    JOIN agent_manager.agent_camera_assignments c
                      ON c.tenant_id = a.tenant_id AND c.agent_id = a.id
                    WHERE a.tenant_id = ? AND a.id = ? AND c.camera_id = ?
                    """, tenantId, agentId, cameraId);
            return new MediaAssignmentSnapshot(tenantId, agentId, cameraId,
                    ((Number) row.get("control_session_epoch")).longValue(),
                    ((Number) row.get("desired_generation")).longValue(), Boolean.TRUE.equals(row.get("assigned")));
        } catch (EmptyResultDataAccessException missing) {
            throw new AssignmentNotFoundException();
        }
    }

    @Transactional
    public void assign(UUID tenantId, UUID actorId, UUID agentId, UUID cameraId) {
        requireAssignableAgent(tenantId, agentId);
        if (!cameras.isOwnedBy(cameraId, tenantId)) throw new CameraOwnershipException();
        Long generation;
        try {
            generation = jdbc.queryForObject("""
                    INSERT INTO agent_manager.agent_camera_assignments (tenant_id, agent_id, camera_id)
                    VALUES (?, ?, ?)
                    ON CONFLICT (tenant_id, agent_id, camera_id) DO UPDATE
                        SET assigned = TRUE, desired_state = 'STOPPED',
                            desired_generation = agent_manager.agent_camera_assignments.desired_generation + 1,
                            updated_at = now()
                        WHERE agent_manager.agent_camera_assignments.assigned = FALSE
                    RETURNING desired_generation
                    """, Long.class, tenantId, agentId, cameraId);
        } catch (EmptyResultDataAccessException alreadyAssigned) {
            generation = null;
        }
        if (generation != null) {
            long epoch = agentEpoch(tenantId, agentId);
            outbox.queueDesired(tenantId, agentId, cameraId, epoch, generation, "STOPPED");
            audit(tenantId, agentId, "CAMERA_ASSIGNED", actorId, Map.of("cameraId", cameraId.toString()));
        }
    }

    @Transactional
    public void unassign(UUID tenantId, UUID actorId, UUID agentId, UUID cameraId) {
        Long generation;
        try {
            generation = jdbc.queryForObject("""
                    UPDATE agent_manager.agent_camera_assignments SET assigned = FALSE, desired_state = 'STOPPED',
                        desired_generation = desired_generation + 1, updated_at = now()
                    WHERE tenant_id = ? AND agent_id = ? AND camera_id = ? AND assigned = TRUE
                    RETURNING desired_generation
                    """, Long.class, tenantId, agentId, cameraId);
        } catch (EmptyResultDataAccessException missing) {
            throw new AssignmentNotFoundException();
        }
        outbox.queueUnassign(tenantId, agentId, cameraId, agentEpoch(tenantId, agentId), generation);
        audit(tenantId, agentId, "CAMERA_UNASSIGNED", actorId, Map.of("cameraId", cameraId.toString()));
    }

    @Transactional
    public AssignmentView setDesiredState(UUID tenantId, UUID actorId, UUID agentId, UUID cameraId, String desiredState) {
        if (!"RUNNING".equals(desiredState) && !"STOPPED".equals(desiredState)) throw new IllegalArgumentException("Unsupported desired state");
        requireAssignableAgent(tenantId, agentId);
        int updated = jdbc.update("""
                UPDATE agent_manager.agent_camera_assignments
                SET desired_state = ?, desired_generation = desired_generation + 1, updated_at = now()
                WHERE tenant_id = ? AND agent_id = ? AND camera_id = ? AND assigned = TRUE AND desired_state <> ?
                """, desiredState, tenantId, agentId, cameraId, desiredState);
        if (updated > 0) {
            long generation = jdbc.queryForObject("""
                    SELECT desired_generation FROM agent_manager.agent_camera_assignments
                    WHERE tenant_id = ? AND agent_id = ? AND camera_id = ? AND assigned = TRUE
                    """, Long.class, tenantId, agentId, cameraId);
            outbox.queueDesired(tenantId, agentId, cameraId, agentEpoch(tenantId, agentId), generation, desiredState);
            audit(tenantId, agentId, "DESIRED_STATE_CHANGED", actorId,
                    Map.of("cameraId", cameraId.toString(), "desiredState", desiredState));
        }
        return desired(tenantId, agentId, cameraId);
    }

    public List<AssignmentView> desired(UUID tenantId, UUID agentId) {
        get(tenantId, agentId);
        return jdbc.query("""
                SELECT camera_id, desired_state, desired_generation, updated_at
                FROM agent_manager.agent_camera_assignments WHERE tenant_id = ? AND agent_id = ? AND assigned = TRUE ORDER BY camera_id
                """, (rs, row) -> new AssignmentView(rs.getObject("camera_id", UUID.class), rs.getString("desired_state"),
                rs.getLong("desired_generation"), rs.getTimestamp("updated_at").toInstant()), tenantId, agentId);
    }

    public List<ControlAssignment> controlSnapshot(UUID tenantId, UUID agentId) {
        get(tenantId, agentId);
        return jdbc.query("""
                SELECT camera_id, desired_state, desired_generation, assigned, updated_at
                FROM agent_manager.agent_camera_assignments WHERE tenant_id = ? AND agent_id = ? ORDER BY camera_id
                """, (rs, row) -> new ControlAssignment(rs.getObject("camera_id", UUID.class), rs.getString("desired_state"),
                rs.getLong("desired_generation"), rs.getBoolean("assigned"), rs.getTimestamp("updated_at").toInstant()), tenantId, agentId);
    }

    public AssignmentView desired(UUID tenantId, UUID agentId, UUID cameraId) {
        try {
            return jdbc.queryForObject("""
                    SELECT camera_id, desired_state, desired_generation, updated_at
                    FROM agent_manager.agent_camera_assignments WHERE tenant_id = ? AND agent_id = ? AND camera_id = ? AND assigned = TRUE
                    """, (rs, row) -> new AssignmentView(rs.getObject("camera_id", UUID.class), rs.getString("desired_state"),
                    rs.getLong("desired_generation"), rs.getTimestamp("updated_at").toInstant()), tenantId, agentId, cameraId);
        } catch (EmptyResultDataAccessException missing) {
            throw new AssignmentNotFoundException();
        }
    }

    @Transactional
    public AgentView lifecycle(UUID tenantId, UUID actorId, UUID agentId, String state) {
        if (!"DISABLED".equals(state) && !"REVOKED".equals(state)) throw new IllegalArgumentException("Unsupported lifecycle state");
        int updated = jdbc.update("""
                UPDATE agent_manager.agents SET lifecycle_state = ?, control_session_epoch = control_session_epoch + 1, updated_at = now()
                WHERE tenant_id = ? AND id = ? AND lifecycle_state <> 'REVOKED'
                """, state, tenantId, agentId);
        if (updated == 0) get(tenantId, agentId);
        else {
            certificates.revokeAll(tenantId, agentId, state);
            audit(tenantId, agentId, "AGENT_" + state, actorId, Map.of());
        }
        return get(tenantId, agentId);
    }

    /** Called only by the future mTLS-authenticated control-session adapter. */
    @Transactional
    public long openAuthenticatedSession(UUID tenantId, UUID agentId, String certificateFingerprint) {
        if (certificateFingerprint == null || certificateFingerprint.isBlank()) throw new IllegalArgumentException("Fingerprint required");
        try {
            Map<String, Object> agent = jdbc.queryForMap("""
                    SELECT lifecycle_state, identity_fingerprint, control_session_epoch FROM agent_manager.agents
                    WHERE tenant_id = ? AND id = ? FOR UPDATE
                    """, tenantId, agentId);
            String currentState = (String) agent.get("lifecycle_state");
            String currentFingerprint = (String) agent.get("identity_fingerprint");
            long currentEpoch = ((Number) agent.get("control_session_epoch")).longValue();
            if (!("PENDING_MTLS".equals(currentState) || "ACTIVE".equals(currentState))
                    || (currentFingerprint != null && !MessageDigest.isEqual(
                    currentFingerprint.getBytes(StandardCharsets.US_ASCII), certificateFingerprint.getBytes(StandardCharsets.US_ASCII)))) {
                throw new AgentNotFoundException();
            }
            int updated = jdbc.update("""
                    UPDATE agent_manager.agents SET lifecycle_state = 'ACTIVE', identity_fingerprint = ?,
                        control_session_epoch = control_session_epoch + 1, connected_at = now(), updated_at = now()
                    WHERE tenant_id = ? AND id = ? AND control_session_epoch = ?
                    """, certificateFingerprint, tenantId, agentId, currentEpoch);
            if (updated != 1) throw new AgentNotFoundException();
            jdbc.update("UPDATE agent_manager.agents SET last_heartbeat_at = now() WHERE tenant_id = ? AND id = ? AND control_session_epoch = ?",
                    tenantId, agentId, currentEpoch + 1);
            return currentEpoch + 1;
        } catch (EmptyResultDataAccessException missingOrRevoked) {
            throw new AgentNotFoundException();
        }
    }

    /** Called only by the future mTLS-authenticated control-session adapter; stale epochs cannot refresh state. */
    @Transactional
    public boolean recordAuthenticatedHeartbeat(UUID tenantId, UUID agentId, long epoch) {
        return jdbc.update("""
                UPDATE agent_manager.agents SET last_heartbeat_at = now(), updated_at = now()
                WHERE tenant_id = ? AND id = ? AND lifecycle_state = 'ACTIVE' AND control_session_epoch = ?
                """, tenantId, agentId, epoch) == 1;
    }

    @Transactional
    public void closeAuthenticatedSession(UUID tenantId, UUID agentId, long epoch) {
        jdbc.update("""
                UPDATE agent_manager.agents SET connected_at = NULL, last_heartbeat_at = NULL, updated_at = now()
                WHERE tenant_id = ? AND id = ? AND control_session_epoch = ?
                """, tenantId, agentId, epoch);
    }

    @Transactional(readOnly = true)
    public boolean isCurrentAuthenticatedSession(UUID tenantId, UUID agentId, long epoch) {
        Integer current = jdbc.queryForObject("""
                SELECT count(*) FROM agent_manager.agents
                WHERE tenant_id = ? AND id = ? AND lifecycle_state = 'ACTIVE' AND control_session_epoch = ?
                """, Integer.class, tenantId, agentId, epoch);
        return current != null && current == 1;
    }

    public List<StaleSession> staleSessions() {
        return jdbc.query("""
                SELECT tenant_id, id, control_session_epoch FROM agent_manager.agents
                WHERE lifecycle_state = 'ACTIVE' AND last_heartbeat_at < now() - INTERVAL '45 seconds'
                """, (rs, row) -> new StaleSession(rs.getObject("tenant_id", UUID.class),
                rs.getObject("id", UUID.class), rs.getLong("control_session_epoch")));
    }

    @Transactional
    public boolean expireSessionIfStale(UUID tenantId, UUID agentId, long epoch) {
        return jdbc.update("""
                UPDATE agent_manager.agents SET connected_at = NULL, last_heartbeat_at = NULL,
                    control_session_epoch = control_session_epoch + 1, updated_at = now()
                WHERE tenant_id = ? AND id = ? AND lifecycle_state = 'ACTIVE'
                    AND control_session_epoch = ? AND last_heartbeat_at < now() - INTERVAL '45 seconds'
                """, tenantId, agentId, epoch) == 1;
    }

    private AgentView agentView(UUID id, UUID tenantId, String name, String state, long epoch, Instant lastSeen) {
        boolean connected = "ACTIVE".equals(state) && lastSeen != null && lastSeen.plus(HEARTBEAT_FRESHNESS).isAfter(Instant.now());
        return new AgentView(id, tenantId, name, state, connected ? "CONNECTED" : "OFFLINE", epoch, lastSeen);
    }

    private void requireAssignableAgent(UUID tenantId, UUID agentId) {
        Integer active = jdbc.queryForObject("SELECT count(*) FROM agent_manager.agents WHERE tenant_id = ? AND id = ? AND lifecycle_state IN ('PENDING_MTLS', 'ACTIVE')",
                Integer.class, tenantId, agentId);
        if (active == null || active == 0) throw new AgentNotFoundException();
    }

    private long agentEpoch(UUID tenantId, UUID agentId) {
        try {
            return jdbc.queryForObject("SELECT control_session_epoch FROM agent_manager.agents WHERE tenant_id = ? AND id = ?",
                    Long.class, tenantId, agentId);
        } catch (EmptyResultDataAccessException missing) {
            throw new AgentNotFoundException();
        }
    }

    private void audit(UUID tenantId, UUID agentId, String event, UUID actorId, Map<String, String> metadata) {
        jdbc.update("""
                INSERT INTO agent_manager.lifecycle_events (tenant_id, agent_id, event_type, actor_id, metadata)
                VALUES (?, ?, ?, ?, ?)
                """, tenantId, agentId, event, actorId, toJson(metadata));
    }

    private static String toJson(Map<String, String> metadata) {
        return "{" + metadata.entrySet().stream().map(e -> "\"" + e.getKey() + "\":\"" + e.getValue().replace("\\", "\\\\").replace("\"", "\\\"") + "\"")
                .collect(java.util.stream.Collectors.joining(",")) + "}";
    }

    private static String digest(String credential) {
        try {
            byte[] hash = MessageDigest.getInstance("SHA-256").digest(credential.getBytes(StandardCharsets.US_ASCII));
            return java.util.HexFormat.of().formatHex(hash);
        } catch (Exception impossible) { throw new IllegalStateException(impossible); }
    }

    private static void verifyProof(String credential, String keyFingerprint, byte[] publicKeyBytes, byte[] proofBytes) {
        try {
            var key = KeyFactory.getInstance("Ed25519").generatePublic(new X509EncodedKeySpec(publicKeyBytes));
            Signature verifier = Signature.getInstance("Ed25519");
            verifier.initVerify(key);
            verifier.update(("AGENT_MANAGER_ENROLLMENT_V1\n" + credential + "\n" + keyFingerprint).getBytes(StandardCharsets.US_ASCII));
            if (!verifier.verify(proofBytes)) throw new InvalidEnrollmentException();
        } catch (InvalidEnrollmentException invalid) {
            throw invalid;
        } catch (Exception invalid) {
            throw new InvalidEnrollmentException();
        }
    }

    private static Instant asInstant(Object value) {
        if (value instanceof java.sql.Timestamp timestamp) return timestamp.toInstant();
        if (value instanceof java.time.OffsetDateTime offsetDateTime) return offsetDateTime.toInstant();
        if (value instanceof Instant instant) return instant;
        throw new IllegalStateException("Unsupported database timestamp type");
    }

    private static void requireName(String name) {
        if (name == null || name.isBlank() || name.trim().length() > 120) throw new IllegalArgumentException("Agent name is required and limited to 120 characters");
    }

    public record EnrollmentCreated(UUID enrollmentId, String credential, Instant expiresAt) {}
    public record EnrollmentRedeemed(UUID agentId, UUID tenantId, String name, String state, String enrollmentKeyFingerprint,
                                     com.coltrack.agentmanager.security.AgentCertificateIssuer.IssuedCertificate certificate) {}
    public record AgentView(UUID agentId, UUID tenantId, String name, String lifecycleState, String connectivityState,
                            long controlSessionEpoch, Instant lastHeartbeatAt) {}
    public record AssignmentView(UUID cameraId, String desiredState, long generation, Instant updatedAt) {}
    public record ControlAssignment(UUID cameraId, String desiredState, long generation, boolean assigned, Instant updatedAt) {}
    public record MediaAssignmentSnapshot(UUID tenantId, UUID agentId, UUID cameraId, long sessionEpoch,
                                          long assignmentGeneration, boolean assigned) {}
    public record StaleSession(UUID tenantId, UUID agentId, long epoch) {}
    public static class InvalidEnrollmentException extends RuntimeException {}
    public static class AgentNotFoundException extends RuntimeException {}
    public static class CameraOwnershipException extends RuntimeException {}
    public static class AssignmentNotFoundException extends RuntimeException {}
}
