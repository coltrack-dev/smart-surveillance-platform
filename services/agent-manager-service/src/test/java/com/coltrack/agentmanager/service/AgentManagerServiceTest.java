package com.coltrack.agentmanager.service;

import com.coltrack.agentmanager.camera.CameraOwnershipClient;
import org.h2.jdbcx.JdbcDataSource;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.flywaydb.core.Flyway;

import java.time.Duration;
import java.time.Instant;
import java.nio.charset.StandardCharsets;
import java.security.KeyPairGenerator;
import java.security.MessageDigest;
import java.security.Signature;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.*;

class AgentManagerServiceTest {
    private JdbcTemplate jdbc;
    private AgentManagerService service;
    private TransactionTemplate transactions;
    private CameraOwnershipClient cameras;
    private final UUID tenant = UUID.randomUUID();
    private final UUID actor = UUID.randomUUID();

    @BeforeEach
    void setUp() {
        JdbcDataSource dataSource = new JdbcDataSource();
        dataSource.setURL("jdbc:h2:mem:agent-manager-" + UUID.randomUUID() + ";MODE=PostgreSQL;DB_CLOSE_DELAY=-1");
        dataSource.setUser("sa");
        Flyway.configure().dataSource(dataSource).schemas("agent_manager").defaultSchema("agent_manager")
                .locations("classpath:db/migration").load().migrate();
        jdbc = new JdbcTemplate(dataSource);
        transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
        cameras = mock(CameraOwnershipClient.class);
        service = new AgentManagerService(jdbc, cameras, Duration.ofMinutes(15));
    }

    @Test
    void enrollmentRegistersAgentFromServerOwnedTenantAndPersistsOnlyCredentialDigest() {
        var enrollment = service.createEnrollment(tenant, actor, "edge-east");
        assertFalse(enrollment.credential().isBlank());
        assertEquals(0, jdbc.queryForObject("SELECT count(*) FROM agent_manager.enrollments WHERE token_hash = ?", Integer.class,
                enrollment.credential()));
        var agent = redeem(enrollment.credential());
        assertEquals(tenant, agent.tenantId());
        assertEquals("PENDING_MTLS", agent.state());
        assertThrows(AgentManagerService.InvalidEnrollmentException.class, () -> redeem(enrollment.credential()));
    }

    @Test
    void rejectsInvalidAndExpiredEnrollmentCredentials() {
        assertThrows(AgentManagerService.InvalidEnrollmentException.class, () -> redeem("not-a-credential"));
        var enrollment = service.createEnrollment(tenant, actor, "edge-expiring");
        assertThrows(AgentManagerService.InvalidEnrollmentException.class, () -> redeemWithInvalidProof(enrollment.credential()));
        Instant expired = Instant.now().minusSeconds(1);
        jdbc.update("UPDATE agent_manager.enrollments SET expires_at = ?, created_at = ? WHERE id = ?",
                java.sql.Timestamp.from(expired), java.sql.Timestamp.from(expired.minusSeconds(900)), enrollment.enrollmentId());
        assertThrows(AgentManagerService.InvalidEnrollmentException.class, () -> redeem(enrollment.credential()));
    }

    @Test
    void concurrentRedemptionCreatesExactlyOneAgent() throws Exception {
        var enrollment = service.createEnrollment(tenant, actor, "edge-race");
        var start = new CountDownLatch(1);
        try (var executor = Executors.newFixedThreadPool(2)) {
            var first = executor.submit(() -> redeemAfter(start, enrollment.credential()));
            var second = executor.submit(() -> redeemAfter(start, enrollment.credential()));
            start.countDown();
            int successful = (first.get(10, TimeUnit.SECONDS) ? 1 : 0) + (second.get(10, TimeUnit.SECONDS) ? 1 : 0);
            assertEquals(1, successful);
            assertEquals(1, jdbc.queryForObject("SELECT count(*) FROM agent_manager.agents WHERE tenant_id = ?", Integer.class, tenant));
        }
    }

    @Test
    void tenantScopedReadsDoNotExposeAnotherTenantAgent() {
        var agent = redeem(service.createEnrollment(tenant, actor, "tenant-a").credential());
        assertEquals(1, service.list(tenant).size());
        assertTrue(service.list(UUID.randomUUID()).isEmpty());
        assertThrows(AgentManagerService.AgentNotFoundException.class, () -> service.get(UUID.randomUUID(), agent.agentId()));
    }

    @Test
    void assignmentValidatesPersistedCameraOwnerAndTracksDesiredGeneration() {
        UUID cameraId = UUID.randomUUID();
        var agent = redeem(service.createEnrollment(tenant, actor, "edge-assignment").credential());
        when(cameras.isOwnedBy(cameraId, tenant)).thenReturn(true);
        service.assign(tenant, actor, agent.agentId(), cameraId);
        service.openAuthenticatedSession(tenant, agent.agentId(), "sha256:fingerprint");
        assertEquals("STOPPED", service.desired(tenant, agent.agentId(), cameraId).desiredState());
        var running = service.setDesiredState(tenant, actor, agent.agentId(), cameraId, "RUNNING");
        assertEquals(2, running.generation());
        assertEquals(2, service.setDesiredState(tenant, actor, agent.agentId(), cameraId, "RUNNING").generation());
        service.unassign(tenant, actor, agent.agentId(), cameraId);
        assertThrows(AgentManagerService.AssignmentNotFoundException.class, () -> service.desired(tenant, agent.agentId(), cameraId));

        UUID foreignCamera = UUID.randomUUID();
        when(cameras.isOwnedBy(foreignCamera, tenant)).thenReturn(false);
        assertThrows(AgentManagerService.CameraOwnershipException.class, () -> service.assign(tenant, actor, agent.agentId(), foreignCamera));
    }

    @Test
    void disableAndRevokeFenceSessionsAndPreventAssignments() {
        var agent = redeem(service.createEnrollment(tenant, actor, "edge-lifecycle").credential());
        long epoch = service.openAuthenticatedSession(tenant, agent.agentId(), "fingerprint-1");
        assertTrue(service.recordAuthenticatedHeartbeat(tenant, agent.agentId(), epoch));
        assertFalse(service.recordAuthenticatedHeartbeat(tenant, agent.agentId(), epoch - 1));
        assertThrows(AgentManagerService.AgentNotFoundException.class,
                () -> service.openAuthenticatedSession(tenant, agent.agentId(), "different-identity"));
        var disabled = service.lifecycle(tenant, actor, agent.agentId(), "DISABLED");
        assertEquals("DISABLED", disabled.lifecycleState());
        assertFalse(service.recordAuthenticatedHeartbeat(tenant, agent.agentId(), epoch));
        assertThrows(AgentManagerService.AgentNotFoundException.class,
                () -> service.openAuthenticatedSession(tenant, agent.agentId(), "fingerprint-1"));
        var revoked = service.lifecycle(tenant, actor, agent.agentId(), "REVOKED");
        assertEquals("REVOKED", revoked.lifecycleState());
    }

    private boolean redeemAfter(CountDownLatch start, String credential) throws InterruptedException {
        start.await();
        try {
            transactions.executeWithoutResult(status -> redeem(credential));
            return true;
        } catch (AgentManagerService.InvalidEnrollmentException invalid) {
            return false;
        }
    }

    private AgentManagerService.EnrollmentRedeemed redeem(String credential) {
        try {
            var pair = KeyPairGenerator.getInstance("Ed25519").generateKeyPair();
            byte[] publicKey = pair.getPublic().getEncoded();
            String encodedKey = java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(publicKey);
            String fingerprint = java.util.HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                    .digest(encodedKey.getBytes(StandardCharsets.US_ASCII)));
            Signature signer = Signature.getInstance("Ed25519");
            signer.initSign(pair.getPrivate());
            signer.update(("AGENT_MANAGER_ENROLLMENT_V1\n" + credential + "\n" + fingerprint).getBytes(StandardCharsets.US_ASCII));
            String proof = java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(signer.sign());
            return service.redeemEnrollment(credential, encodedKey, proof);
        } catch (RuntimeException error) {
            throw error;
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
    }

    private AgentManagerService.EnrollmentRedeemed redeemWithInvalidProof(String credential) throws Exception {
        var pair = KeyPairGenerator.getInstance("Ed25519").generateKeyPair();
        String encodedKey = java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(pair.getPublic().getEncoded());
        return service.redeemEnrollment(credential, encodedKey,
                java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(new byte[64]));
    }
}
