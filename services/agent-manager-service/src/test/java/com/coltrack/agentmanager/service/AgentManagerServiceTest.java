package com.coltrack.agentmanager.service;

import com.coltrack.agentmanager.camera.CameraOwnershipClient;
import com.coltrack.agentmanager.control.AgentControlHandshakeInterceptor;
import com.coltrack.agentmanager.security.TestPki;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.flywaydb.core.Flyway;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.http.server.ServletServerHttpRequest;
import org.springframework.http.server.ServletServerHttpResponse;
import org.springframework.web.socket.WebSocketHandler;

import java.time.Duration;
import java.time.Instant;
import java.nio.charset.StandardCharsets;
import java.security.KeyPairGenerator;
import java.security.MessageDigest;
import java.security.Signature;
import java.util.UUID;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.*;

@Testcontainers
class AgentManagerServiceTest {
    @Container
    static final PostgreSQLContainer<?> POSTGRES = new PostgreSQLContainer<>("postgres:16-alpine")
            .withDatabaseName("agent_manager_test").withUsername("agent_manager_test").withPassword("integration-password");
    private JdbcTemplate jdbc;
    private AgentManagerService service;
    private TransactionTemplate transactions;
    private CameraOwnershipClient cameras;
    private AgentCertificateService certificateService;
    private TestPki pki;
    private final UUID tenant = UUID.randomUUID();
    private final UUID actor = UUID.randomUUID();

    @BeforeEach
    void setUp() {
        DriverManagerDataSource dataSource = new DriverManagerDataSource(POSTGRES.getJdbcUrl(), POSTGRES.getUsername(), POSTGRES.getPassword());
        JdbcTemplate before = new JdbcTemplate(dataSource);
        before.execute("DROP SCHEMA IF EXISTS agent_manager CASCADE");
        Flyway.configure().dataSource(dataSource).schemas("agent_manager").defaultSchema("agent_manager")
                .locations("classpath:db/migration").load().migrate();
        jdbc = new JdbcTemplate(dataSource);
        transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
        cameras = mock(CameraOwnershipClient.class);
        pki = TestPki.create();
        certificateService = new AgentCertificateService(jdbc, pki.issuer(), pki.issuer());
        service = new AgentManagerService(jdbc, cameras, certificateService, new EnrollmentRateLimiter(jdbc),
                new AgentCommandOutbox(jdbc), Duration.ofMinutes(15));
    }

    @AfterEach
    void removeTestCa() { if (pki != null) pki.close(); }

    @Test
    void enrollmentRegistersAgentFromServerOwnedTenantAndPersistsOnlyCredentialDigest() throws Exception {
        var enrollment = service.createEnrollment(tenant, actor, "edge-east");
        assertFalse(enrollment.credential().isBlank());
        assertEquals(0, jdbc.queryForObject("SELECT count(*) FROM agent_manager.enrollments WHERE token_hash = ?", Integer.class,
                enrollment.credential()));
        var agent = redeem(enrollment.credential());
        assertEquals(tenant, agent.tenantId());
        assertEquals("PENDING_MTLS", agent.state());
        assertTrue(agent.certificate().certificatePem().contains("BEGIN CERTIFICATE"));
        assertEquals(1, jdbc.queryForObject("SELECT count(*) FROM agent_manager.agent_certificates WHERE tenant_id = ? AND agent_id = ?", Integer.class,
                tenant, agent.agentId()));
        assertEquals(agent.agentId(), certificateService.authenticateFingerprint(agent.certificate().fingerprint()).agentId());
        var chain = java.security.cert.CertificateFactory.getInstance("X.509").generateCertificates(
                new java.io.ByteArrayInputStream(agent.certificate().certificatePem().getBytes(StandardCharsets.US_ASCII)));
        var leaf = (java.security.cert.X509Certificate) chain.iterator().next();
        leaf.verify(pki.rootCertificate().getPublicKey());
        assertEquals(agent.agentId().toString(), new javax.naming.ldap.LdapName(
                leaf.getSubjectX500Principal().getName(javax.security.auth.x500.X500Principal.RFC2253)).getRdns().stream()
                .filter(rdn -> "CN".equalsIgnoreCase(rdn.getType())).findFirst().orElseThrow().getValue().toString());
        assertTrue(leaf.getExtendedKeyUsage().contains("1.3.6.1.5.5.7.3.2"));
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
    void mediaAuthorizationRequiresCurrentLiveSessionAndAssignedGeneration() {
        UUID cameraId = UUID.randomUUID();
        var agent = redeem(service.createEnrollment(tenant, actor, "edge-media-auth").credential());
        when(cameras.isOwnedBy(cameraId, tenant)).thenReturn(true);
        service.assign(tenant, actor, agent.agentId(), cameraId);
        long epoch = service.openAuthenticatedSession(tenant, agent.agentId(), agent.certificate().fingerprint());
        long generation = service.desired(tenant, agent.agentId(), cameraId).generation();

        assertTrue(service.isCurrentMediaAssignment(tenant, agent.agentId(), cameraId, epoch, generation));
        assertFalse(service.isCurrentMediaAssignment(UUID.randomUUID(), agent.agentId(), cameraId, epoch, generation));
        assertFalse(service.isCurrentMediaAssignment(tenant, agent.agentId(), cameraId, epoch - 1, generation));
        assertFalse(service.isCurrentMediaAssignment(tenant, agent.agentId(), UUID.randomUUID(), epoch, generation));

        long reconnectedEpoch = service.openAuthenticatedSession(tenant, agent.agentId(), agent.certificate().fingerprint());
        assertFalse(service.isCurrentMediaAssignment(tenant, agent.agentId(), cameraId, epoch, generation));
        assertTrue(service.isCurrentMediaAssignment(tenant, agent.agentId(), cameraId, reconnectedEpoch, generation));
        service.closeAuthenticatedSession(tenant, agent.agentId(), reconnectedEpoch);
        assertFalse(service.isCurrentMediaAssignment(tenant, agent.agentId(), cameraId, reconnectedEpoch, generation));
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
        assertThrows(AgentCertificateService.InvalidCertificateException.class,
                () -> certificateService.authenticateFingerprint(agent.certificate().fingerprint()));
    }

    @Test
    void certificateRenewalAndRotationRevokeOldIdentityAndFenceSession() throws Exception {
        var agent = redeem(service.createEnrollment(tenant, actor, "edge-certificate").credential());
        long epoch = service.openAuthenticatedSession(tenant, agent.agentId(), agent.certificate().fingerprint());
        var renewed = certificateService.renew(tenant, agent.agentId(), agent.certificate().fingerprint()).certificate();
        assertThrows(AgentCertificateService.InvalidCertificateException.class,
                () -> certificateService.authenticateFingerprint(agent.certificate().fingerprint()));
        assertEquals(agent.agentId(), certificateService.authenticateFingerprint(renewed.fingerprint()).agentId());
        assertFalse(service.recordAuthenticatedHeartbeat(tenant, agent.agentId(), epoch));

        var pair = KeyPairGenerator.getInstance("Ed25519").generateKeyPair();
        String encodedKey = java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(pair.getPublic().getEncoded());
        String keyFingerprint = java.util.HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                .digest(encodedKey.getBytes(StandardCharsets.US_ASCII)));
        Signature signer = Signature.getInstance("Ed25519");
        signer.initSign(pair.getPrivate());
        signer.update(("AGENT_CERT_ROTATION_V1\n" + agent.agentId() + "\n" + keyFingerprint).getBytes(StandardCharsets.US_ASCII));
        String proof = java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(signer.sign());
        var rotated = certificateService.rotate(tenant, agent.agentId(), encodedKey, proof, actor).certificate();
        assertThrows(AgentCertificateService.InvalidCertificateException.class,
                () -> certificateService.authenticateFingerprint(renewed.fingerprint()));
        assertEquals(agent.agentId(), certificateService.authenticateFingerprint(rotated.fingerprint()).agentId());
    }

    @Test
    void postgresConstraintsAndRollbackProtectTheAgentManagerSchema() {
        assertThrows(IllegalStateException.class, () -> transactions.executeWithoutResult(status -> {
            service.createEnrollment(tenant, actor, "rolled-back");
            throw new IllegalStateException("force transaction rollback");
        }));
        assertEquals(0, jdbc.queryForObject("SELECT count(*) FROM agent_manager.enrollments", Integer.class));
        assertEquals(0, jdbc.queryForObject("SELECT count(*) FROM agent_manager.lifecycle_events", Integer.class));

        var agent = redeem(service.createEnrollment(tenant, actor, "constraint-agent").credential());
        assertThrows(DataIntegrityViolationException.class, () -> jdbc.update("""
                UPDATE agent_manager.agents SET lifecycle_state = 'UNKNOWN' WHERE id = ?
                """, agent.agentId()));
        assertThrows(DataIntegrityViolationException.class, () -> jdbc.update("""
                INSERT INTO agent_manager.agent_camera_assignments (tenant_id, agent_id, camera_id) VALUES (?, ?, ?)
                """, tenant, UUID.randomUUID(), UUID.randomUUID()));
    }

    @Test
    void runtimeDatabaseRoleHasScopedSchemaAccessOnly() throws Exception {
        jdbc.execute("CREATE SCHEMA identity");
        jdbc.execute("CREATE TABLE identity.private_marker (value TEXT NOT NULL)");
        jdbc.execute("REVOKE ALL ON SCHEMA identity FROM PUBLIC");
        jdbc.execute("CREATE ROLE agent_manager_runtime_test NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE");
        jdbc.execute("GRANT USAGE ON SCHEMA agent_manager TO agent_manager_runtime_test");
        jdbc.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA agent_manager TO agent_manager_runtime_test");
        jdbc.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA agent_manager TO agent_manager_runtime_test");
        try (Connection connection = DriverManager.getConnection(POSTGRES.getJdbcUrl(), POSTGRES.getUsername(), POSTGRES.getPassword());
             var statement = connection.createStatement()) {
            statement.execute("SET ROLE agent_manager_runtime_test");
            try (var result = statement.executeQuery("SELECT count(*) FROM agent_manager.agents")) {
                assertTrue(result.next());
            }
            SQLException denied = assertThrows(SQLException.class, () -> statement.executeQuery("SELECT * FROM identity.private_marker"));
            assertEquals("42501", denied.getSQLState());
            statement.execute("RESET ROLE");
        }
    }

    @Test
    void commandOutboxReconcilesReconnectsFencesEpochAndMakesAcknowledgementsIdempotent() {
        UUID cameraId = UUID.randomUUID();
        var agent = redeem(service.createEnrollment(tenant, actor, "edge-control").credential());
        when(cameras.isOwnedBy(cameraId, tenant)).thenReturn(true);
        service.assign(tenant, actor, agent.agentId(), cameraId);
        long firstEpoch = service.openAuthenticatedSession(tenant, agent.agentId(), agent.certificate().fingerprint());
        var outbox = new AgentCommandOutbox(jdbc);
        var firstSync = outbox.synchronize(tenant, agent.agentId(), firstEpoch);
        assertEquals(1, firstSync.size());
        assertEquals("STOP", firstSync.getFirst().action());
        service.setDesiredState(tenant, actor, agent.agentId(), cameraId, "RUNNING");
        var commands = outbox.pending(tenant, agent.agentId(), firstEpoch);
        assertEquals(2, commands.size());

        long reconnectEpoch = service.openAuthenticatedSession(tenant, agent.agentId(), agent.certificate().fingerprint());
        assertTrue(reconnectEpoch > firstEpoch);
        var reconciled = outbox.synchronize(tenant, agent.agentId(), reconnectEpoch);
        assertEquals(1, reconciled.size());
        assertEquals("START", reconciled.getFirst().action());
        assertEquals(AgentCommandOutbox.AckResult.STALE,
                outbox.acknowledge(tenant, agent.agentId(), reconnectEpoch, commands.getLast().commandId(),
                        commands.getLast().generation(), "RUNNING", null));
        assertEquals(AgentCommandOutbox.AckResult.APPLIED,
                outbox.acknowledge(tenant, agent.agentId(), reconnectEpoch, reconciled.getFirst().commandId(),
                        reconciled.getFirst().generation(), "ACCEPTED", null));
        assertEquals(AgentCommandOutbox.AckResult.REPLAY,
                outbox.acknowledge(tenant, agent.agentId(), reconnectEpoch, reconciled.getFirst().commandId(),
                        reconciled.getFirst().generation(), "ACCEPTED", null));
        service.unassign(tenant, actor, agent.agentId(), cameraId);
        var afterUnassign = outbox.synchronize(tenant, agent.agentId(), reconnectEpoch);
        assertTrue(afterUnassign.stream().anyMatch(command -> "UNASSIGN".equals(command.action())));
        var assignmentTombstone = service.controlSnapshot(tenant, agent.agentId()).stream()
                .filter(assignment -> assignment.cameraId().equals(cameraId)).findFirst().orElseThrow();
        assertFalse(assignmentTombstone.assigned());
    }

    @Test
    void certificateIdentityIsDerivedFromVerifiedFingerprintAndRevocationIsImmediate() {
        var agent = redeem(service.createEnrollment(tenant, actor, "edge-identity").credential());
        var identity = certificateService.authenticateFingerprint(agent.certificate().fingerprint());
        assertEquals(agent.agentId(), identity.agentId());
        assertEquals(tenant, identity.tenantId());
        assertThrows(AgentCertificateService.InvalidCertificateException.class,
                () -> certificateService.authenticateFingerprint("00".repeat(32)));
        certificateService.revoke(tenant, agent.agentId(), agent.certificate().serialNumber(), "COMPROMISED", actor);
        assertThrows(AgentCertificateService.InvalidCertificateException.class,
                () -> certificateService.authenticateFingerprint(agent.certificate().fingerprint()));
        assertEquals("AGENT_CERTIFICATE_REVOKED", jdbc.queryForObject("""
                SELECT event_type FROM agent_manager.lifecycle_events WHERE tenant_id = ? AND agent_id = ?
                ORDER BY event_at DESC LIMIT 1
                """, String.class, tenant, agent.agentId()));
    }

    @Test
    void heartbeatTimeoutMarksAgentOfflineAndInvalidatesItsSession() {
        var agent = redeem(service.createEnrollment(tenant, actor, "edge-heartbeat-timeout").credential());
        long epoch = service.openAuthenticatedSession(tenant, agent.agentId(), agent.certificate().fingerprint());
        assertTrue(service.recordAuthenticatedHeartbeat(tenant, agent.agentId(), epoch));
        jdbc.update("UPDATE agent_manager.agents SET last_heartbeat_at = now() - INTERVAL '60 seconds' WHERE id = ?", agent.agentId());
        var stale = service.staleSessions();
        assertEquals(1, stale.size());
        assertEquals(agent.agentId(), stale.getFirst().agentId());
        assertTrue(service.expireSessionIfStale(tenant, agent.agentId(), epoch));
        assertFalse(service.recordAuthenticatedHeartbeat(tenant, agent.agentId(), epoch));
        assertNull(service.get(tenant, agent.agentId()).lastHeartbeatAt());
    }

    @Test
    void certificateKeyMismatchIsRejectedAndDesiredStateRecoversAfterServiceRestart() {
        UUID cameraId = UUID.randomUUID();
        var agent = redeem(service.createEnrollment(tenant, actor, "edge-restart-recovery").credential());
        String storedKeyFingerprint = jdbc.queryForObject("""
                SELECT public_key_fingerprint FROM agent_manager.agent_certificates WHERE certificate_fingerprint = ?
                """, String.class, agent.certificate().fingerprint());
        jdbc.update("UPDATE agent_manager.agent_certificates SET public_key_fingerprint = ? WHERE certificate_fingerprint = ?",
                "ff".repeat(32), agent.certificate().fingerprint());
        assertThrows(AgentCertificateService.InvalidCertificateException.class,
                () -> certificateService.authenticateFingerprint(agent.certificate().fingerprint()));
        jdbc.update("UPDATE agent_manager.agent_certificates SET public_key_fingerprint = ? WHERE certificate_fingerprint = ?",
                storedKeyFingerprint, agent.certificate().fingerprint());

        when(cameras.isOwnedBy(cameraId, tenant)).thenReturn(true);
        service.assign(tenant, actor, agent.agentId(), cameraId);
        service.setDesiredState(tenant, actor, agent.agentId(), cameraId, "RUNNING");
        long beforeRestart = service.openAuthenticatedSession(tenant, agent.agentId(), agent.certificate().fingerprint());
        AgentManagerService restartedAgents = new AgentManagerService(jdbc, cameras, certificateService,
                new EnrollmentRateLimiter(jdbc), new AgentCommandOutbox(jdbc), Duration.ofMinutes(15));
        AgentCommandOutbox restartedOutbox = new AgentCommandOutbox(jdbc);
        long afterRestart = restartedAgents.openAuthenticatedSession(tenant, agent.agentId(), agent.certificate().fingerprint());
        assertTrue(afterRestart > beforeRestart);
        var recovered = restartedOutbox.synchronize(tenant, agent.agentId(), afterRestart);
        assertEquals(1, recovered.size());
        assertEquals("START", recovered.getFirst().action());
        assertEquals(2, recovered.getFirst().generation());
    }

    @Test
    void websocketHandshakeAcceptsOnlyPersistedValidClientCertificate() throws Exception {
        var agent = redeem(service.createEnrollment(tenant, actor, "edge-handshake").credential());
        var chain = java.security.cert.CertificateFactory.getInstance("X.509").generateCertificates(
                new java.io.ByteArrayInputStream(agent.certificate().certificatePem().getBytes(StandardCharsets.US_ASCII)));
        var leaf = (java.security.cert.X509Certificate) chain.iterator().next();
        var interceptor = new AgentControlHandshakeInterceptor(certificateService);
        WebSocketHandler handler = mock(WebSocketHandler.class);

        MockHttpServletRequest validRequest = new MockHttpServletRequest();
        validRequest.setAttribute("jakarta.servlet.request.X509Certificate", new java.security.cert.X509Certificate[]{leaf});
        java.util.Map<String, Object> attributes = new java.util.HashMap<>();
        assertTrue(interceptor.beforeHandshake(new ServletServerHttpRequest(validRequest),
                new ServletServerHttpResponse(new MockHttpServletResponse()), handler, attributes));
        var identity = (AgentCertificateService.CertificateIdentity) attributes.get(AgentControlHandshakeInterceptor.IDENTITY_ATTRIBUTE);
        assertEquals(agent.agentId(), identity.agentId());
        assertEquals(tenant, identity.tenantId());

        service.lifecycle(tenant, actor, agent.agentId(), "DISABLED");
        MockHttpServletRequest disabledRequest = new MockHttpServletRequest();
        disabledRequest.setAttribute("jakarta.servlet.request.X509Certificate", new java.security.cert.X509Certificate[]{leaf});
        assertFalse(interceptor.beforeHandshake(new ServletServerHttpRequest(disabledRequest),
                new ServletServerHttpResponse(new MockHttpServletResponse()), handler, new java.util.HashMap<>()));
        assertFalse(interceptor.beforeHandshake(new ServletServerHttpRequest(new MockHttpServletRequest()),
                new ServletServerHttpResponse(new MockHttpServletResponse()), handler, new java.util.HashMap<>()));
    }

    @Test
    void connectionEpochIsSerializedAcrossConcurrentAgentConnections() throws Exception {
        var agent = redeem(service.createEnrollment(tenant, actor, "edge-parallel-session").credential());
        CountDownLatch start = new CountDownLatch(1);
        try (var executor = Executors.newFixedThreadPool(2)) {
            var first = executor.submit(() -> openAfter(start, agent));
            var second = executor.submit(() -> openAfter(start, agent));
            start.countDown();
            long epoch1 = first.get(10, TimeUnit.SECONDS);
            long epoch2 = second.get(10, TimeUnit.SECONDS);
            assertNotEquals(epoch1, epoch2);
            assertEquals(2, jdbc.queryForObject("SELECT control_session_epoch FROM agent_manager.agents WHERE id = ?", Long.class, agent.agentId()));
        }
    }

    @Test
    void expiredCertificateAndEnrollmentRateLimitsAreRejected() {
        var agent = redeem(service.createEnrollment(tenant, actor, "edge-expired-certificate").credential());
        jdbc.update("""
                UPDATE agent_manager.agent_certificates SET not_before = now() - INTERVAL '2 minutes', expires_at = now() - INTERVAL '1 minute'
                WHERE certificate_fingerprint = ?
                """, agent.certificate().fingerprint());
        assertThrows(AgentCertificateService.InvalidCertificateException.class,
                () -> certificateService.authenticateFingerprint(agent.certificate().fingerprint()));
        var limiter = new EnrollmentRateLimiter(jdbc);
        for (int i = 0; i < 5; i++) limiter.consume("test", "synthetic-source", 5);
        assertThrows(EnrollmentRateLimiter.RateLimitExceededException.class,
                () -> limiter.consume("test", "synthetic-source", 5));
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

    private long openAfter(CountDownLatch start, AgentManagerService.EnrollmentRedeemed agent) throws InterruptedException {
        start.await();
        return transactions.execute(status -> service.openAuthenticatedSession(tenant, agent.agentId(), agent.certificate().fingerprint()));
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
        return service.redeemEnrollment(credential, encodedKey, proof, "198.51.100.17");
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
                java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(new byte[64]), "198.51.100.17");
    }
}
