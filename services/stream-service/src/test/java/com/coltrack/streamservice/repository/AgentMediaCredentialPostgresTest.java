package com.coltrack.streamservice.repository;

import com.coltrack.streamservice.client.CameraClient;
import com.coltrack.streamservice.client.dto.CameraOwnershipDto;
import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaCredentialProperties;
import com.coltrack.streamservice.service.MediaCredentialCrypto;
import com.coltrack.streamservice.service.MediaCredentialService;
import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.transaction.support.TransactionTemplate;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;

import java.time.Instant;
import java.util.Base64;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

@Testcontainers
class AgentMediaCredentialPostgresTest {
    @Container
    static final PostgreSQLContainer<?> POSTGRES = new PostgreSQLContainer<>("postgres:16-alpine")
            .withDatabaseName("agent_media_test").withUsername("agent_media_test").withPassword("integration-password");
    static JdbcTemplate jdbc;
    static TransactionTemplate transactions;
    static CameraClient cameras;
    static MediaCredentialService credentials;

    @BeforeAll
    static void migrateActualPostgres() {
        DriverManagerDataSource dataSource = new DriverManagerDataSource(POSTGRES.getJdbcUrl(), POSTGRES.getUsername(), POSTGRES.getPassword());
        jdbc = new JdbcTemplate(dataSource);
        jdbc.execute("DO $$ BEGIN CREATE ROLE stream_runtime NOLOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$");
        Flyway.configure().dataSource(dataSource).defaultSchema("public").table("flyway_stream_schema_history")
                .locations("classpath:db/migration").load().migrate();
        transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
        cameras = mock(CameraClient.class);
        MediaCredentialProperties properties = new MediaCredentialProperties();
        properties.setEncryptionKey(Base64.getEncoder().encodeToString(new byte[32]));
        credentials = new MediaCredentialService(new MediaCredentialRepository(jdbc), cameras,
                new MediaCredentialCrypto(properties), java.time.Clock.systemUTC());
    }

    @BeforeEach
    void cleanGrantRows() {
        jdbc.update("DELETE FROM media_credential_sessions");
        jdbc.update("DELETE FROM media_credentials");
    }

    @Test
    void flywayV7AndLeaseLifecycleBindTenantAgentCameraGenerationAndEpoch() {
        UUID tenant = UUID.randomUUID(), agent = UUID.randomUUID(), camera = UUID.randomUUID();
        when(cameras.ownership(camera)).thenReturn(new CameraOwnershipDto(camera, tenant, "ACTIVE"));

        var grant = transactions.execute(status -> credentials.issueOrRenewAgentPublication(tenant, agent, camera, 8, 13).orElseThrow());
        assertEquals(90, grant.leaseExpiresAt().getEpochSecond() - Instant.now().getEpochSecond(), 2);
        assertEquals(tenant + "/" + camera, grant.credential().canonicalPath());
        assertTrue(credentials.authorize(grant.credential().credentialId().toString(), grant.credential().secret(),
                MediaCredentialAction.PUBLISH, tenant + "/" + camera));
        assertFalse(credentials.authorize(grant.credential().credentialId().toString(), grant.credential().secret(),
                MediaCredentialAction.READ, tenant + "/" + camera));
        assertEquals(agent, jdbc.queryForObject("SELECT agent_id FROM media_credentials WHERE credential_id = ?", UUID.class,
                grant.credential().credentialId()));
        assertEquals(8L, jdbc.queryForObject("SELECT assignment_generation FROM media_credentials WHERE credential_id = ?", Long.class,
                grant.credential().credentialId()));
        assertEquals(13L, jdbc.queryForObject("SELECT session_epoch FROM media_credentials WHERE credential_id = ?", Long.class,
                grant.credential().credentialId()));

        var renewed = transactions.execute(status -> credentials.issueOrRenewAgentPublication(tenant, agent, camera, 8, 13).orElseThrow());
        assertEquals(grant.credential().credentialId(), renewed.credential().credentialId());
        assertTrue(renewed.leaseExpiresAt().isAfter(grant.leaseExpiresAt()));

        var stale = transactions.execute(status -> credentials.issueOrRenewAgentPublication(tenant, agent, camera, 8, 14));
        assertTrue(stale.isEmpty());
        assertEquals("REVOKED", jdbc.queryForObject("SELECT state FROM media_credentials WHERE credential_id = ?", String.class,
                grant.credential().credentialId()));
        var next = transactions.execute(status -> credentials.issueOrRenewAgentPublication(tenant, agent, camera, 8, 14).orElseThrow());
        assertNotEquals(grant.credential().credentialId(), next.credential().credentialId());
        assertEquals(7, jdbc.queryForObject("SELECT version FROM flyway_stream_schema_history WHERE success ORDER BY installed_rank DESC LIMIT 1", Integer.class));
    }

    @Test
    void duplicatePublisherAndRevokedReconnectAreRejectedWhileTerminationRemainsPending() {
        UUID tenant = UUID.randomUUID(), agent = UUID.randomUUID(), camera = UUID.randomUUID();
        when(cameras.ownership(camera)).thenReturn(new CameraOwnershipDto(camera, tenant, "ACTIVE"));
        var grant = transactions.execute(status -> credentials.issueOrRenewAgentPublication(tenant, agent, camera, 3, 4).orElseThrow());
        UUID connection = UUID.randomUUID();
        Boolean observed = transactions.execute(status -> credentials.recordAuthorizedAgentConnection(grant.credential().credentialId(), connection));
        assertEquals(Boolean.TRUE, observed);
        assertThrows(DuplicateKeyException.class, () -> transactions.execute(status ->
                credentials.recordAuthorizedAgentConnection(grant.credential().credentialId(), UUID.randomUUID())));

        transactions.executeWithoutResult(status -> credentials.revokeAgentPublication(tenant, agent, camera));
        assertFalse(credentials.authorize(grant.credential().credentialId().toString(), grant.credential().secret(),
                MediaCredentialAction.PUBLISH, tenant + "/" + camera));
        assertEquals(1, credentials.sessionsForAgentGrant(grant.credential().credentialId()).size());
        assertEquals("REVOKED", jdbc.queryForObject("SELECT state FROM media_credentials WHERE credential_id = ?", String.class,
                grant.credential().credentialId()));
    }

    @Test
    void concurrentFirstCapabilityRequestsShareOnePersistedCredential() throws Exception {
        UUID tenant = UUID.randomUUID(), agent = UUID.randomUUID(), camera = UUID.randomUUID();
        when(cameras.ownership(camera)).thenReturn(new CameraOwnershipDto(camera, tenant, "ACTIVE"));
        CountDownLatch ready = new CountDownLatch(2), start = new CountDownLatch(1);
        try (var executor = Executors.newFixedThreadPool(2)) {
            var first = executor.submit(() -> request(tenant, agent, camera, ready, start));
            var second = executor.submit(() -> request(tenant, agent, camera, ready, start));
            assertTrue(ready.await(5, TimeUnit.SECONDS));
            start.countDown();
            var one = first.get(10, TimeUnit.SECONDS);
            var two = second.get(10, TimeUnit.SECONDS);
            assertEquals(one.credential().credentialId(), two.credential().credentialId());
            assertEquals(one.credential().secret(), two.credential().secret());
            assertEquals(1, jdbc.queryForObject("SELECT count(*) FROM media_credentials WHERE camera_id = ? AND state = 'ACTIVE'", Integer.class, camera));
        }
    }

    private static MediaCredentialService.AgentPublicationGrant request(UUID tenant, UUID agent, UUID camera,
            CountDownLatch ready, CountDownLatch start) throws Exception {
        ready.countDown();
        start.await();
        return transactions.execute(status -> credentials.issueOrRenewAgentPublication(tenant, agent, camera, 1, 1).orElseThrow());
    }
}
