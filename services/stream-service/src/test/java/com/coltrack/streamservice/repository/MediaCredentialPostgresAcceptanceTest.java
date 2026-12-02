package com.coltrack.streamservice.repository;

import com.coltrack.streamservice.client.CameraClient;
import com.coltrack.streamservice.client.dto.CameraOwnershipDto;
import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaCredentialProperties;
import com.coltrack.streamservice.media.MediaCredentialRecord;
import com.coltrack.streamservice.media.MediaCredentialState;
import com.coltrack.streamservice.media.IssuedMediaCredential;
import com.coltrack.streamservice.service.MediaCredentialCrypto;
import com.coltrack.streamservice.service.MediaCredentialService;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.util.Arrays;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.spy;
import static org.mockito.Mockito.when;

@EnabledIfEnvironmentVariable(named = "MEDIA_CREDENTIAL_PG_URL", matches = ".+")
class MediaCredentialPostgresAcceptanceTest {
    @Test
    void concurrentRotationPreparationSerializesToOnePreparedVersionInPostgres() throws Exception {
        DriverManagerDataSource dataSource = dataSource();
        JdbcTemplate jdbc = new JdbcTemplate(dataSource);
        MediaCredentialRepository repository = new MediaCredentialRepository(jdbc);
        TransactionTemplate transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
        UUID cameraId = UUID.randomUUID();
        UUID tenantId = UUID.randomUUID();
        repository.create(record(UUID.randomUUID(), cameraId, tenantId, 1, MediaCredentialState.ACTIVE, Instant.now()));

        CameraClient cameras = mock(CameraClient.class);
        when(cameras.ownership(cameraId)).thenReturn(new CameraOwnershipDto(cameraId, tenantId, "ACTIVE"));
        MediaCredentialService service = service(repository, cameras);
        CountDownLatch ready = new CountDownLatch(2);
        CountDownLatch proceed = new CountDownLatch(1);
        try (var executor = Executors.newFixedThreadPool(2)) {
            var first = executor.submit(() -> prepareRotation(transactions, service, cameraId, ready, proceed));
            var second = executor.submit(() -> prepareRotation(transactions, service, cameraId, ready, proceed));
            assertTrue(ready.await(5, TimeUnit.SECONDS));
            proceed.countDown();
            assertNotEquals(first.get(10, TimeUnit.SECONDS), second.get(10, TimeUnit.SECONDS));
            assertEquals(1, jdbc.queryForObject("SELECT count(*) FROM media_credentials WHERE camera_id = ? AND action = 'PUBLISH' AND state = 'ACTIVE'",
                    Integer.class, cameraId));
            assertEquals(1, jdbc.queryForObject("SELECT count(*) FROM media_credentials WHERE camera_id = ? AND action = 'PUBLISH' AND state = 'PREPARED'",
                    Integer.class, cameraId));
            assertEquals(2, jdbc.queryForObject("SELECT max(generation) FROM media_credentials WHERE camera_id = ? AND action = 'PUBLISH'",
                    Integer.class, cameraId));
        } finally {
            proceed.countDown();
            jdbc.update("DELETE FROM media_credentials WHERE camera_id = ?", cameraId);
        }
    }

    @Test
    void concurrentFirstResolutionReturnsOneActiveCredentialPerCameraAction() throws Exception {
        DriverManagerDataSource dataSource = dataSource();
        JdbcTemplate jdbc = new JdbcTemplate(dataSource);
        MediaCredentialRepository repository = new MediaCredentialRepository(jdbc);
        TransactionTemplate transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
        UUID cameraId = UUID.randomUUID();
        UUID tenantId = UUID.randomUUID();
        CameraClient cameras = mock(CameraClient.class);
        when(cameras.ownership(cameraId)).thenReturn(new CameraOwnershipDto(cameraId, tenantId, "ACTIVE"));
        MediaCredentialService service = service(repository, cameras);
        CountDownLatch ready = new CountDownLatch(2);
        CountDownLatch proceed = new CountDownLatch(1);
        try (var executor = Executors.newFixedThreadPool(2)) {
            var first = executor.submit(() -> resolve(transactions, service, cameraId, ready, proceed));
            var second = executor.submit(() -> resolve(transactions, service, cameraId, ready, proceed));
            assertTrue(ready.await(5, TimeUnit.SECONDS));
            proceed.countDown();
            IssuedMediaCredential one = first.get(10, TimeUnit.SECONDS);
            IssuedMediaCredential two = second.get(10, TimeUnit.SECONDS);
            assertEquals(one.credentialId(), two.credentialId());
            assertEquals(one.secret(), two.secret());
            assertEquals(1, jdbc.queryForObject("SELECT count(*) FROM media_credentials WHERE camera_id = ? AND action = 'PUBLISH' AND state = 'ACTIVE'",
                    Integer.class, cameraId));
        } finally {
            proceed.countDown();
            jdbc.update("DELETE FROM media_credentials WHERE camera_id = ?", cameraId);
        }
    }

    @Test
    void concurrentFirstIssuanceKeepsUniqueGenerationAndFailsOneRequestCleanly() throws Exception {
        DriverManagerDataSource dataSource = dataSource();
        JdbcTemplate jdbc = new JdbcTemplate(dataSource);
        MediaCredentialRepository repository = spy(new MediaCredentialRepository(jdbc));
        TransactionTemplate transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));
        UUID cameraId = UUID.randomUUID();
        UUID tenantId = UUID.randomUUID();
        CameraClient cameras = mock(CameraClient.class);
        when(cameras.ownership(cameraId)).thenReturn(new CameraOwnershipDto(cameraId, tenantId, "ACTIVE"));
        MediaCredentialService service = service(repository, cameras);
        CountDownLatch bothPastEmptyScopeLock = new CountDownLatch(2);
        CountDownLatch allowInserts = new CountDownLatch(1);
        doAnswer(invocation -> {
            List<?> scope = (List<?>) invocation.callRealMethod();
            bothPastEmptyScopeLock.countDown();
            await(allowInserts);
            return scope;
        }).when(repository).lockScope(cameraId, MediaCredentialAction.PUBLISH);

        try (var executor = Executors.newFixedThreadPool(2)) {
            var first = executor.submit(() -> issue(transactions, service, cameraId));
            var second = executor.submit(() -> issue(transactions, service, cameraId));
            assertTrue(bothPastEmptyScopeLock.await(5, TimeUnit.SECONDS));
            allowInserts.countDown();
            assertNotEquals(first.get(10, TimeUnit.SECONDS), second.get(10, TimeUnit.SECONDS));
            assertEquals(1, jdbc.queryForObject("SELECT count(*) FROM media_credentials WHERE camera_id = ? AND generation = 1 AND state = 'PREPARED'",
                    Integer.class, cameraId));
        } finally {
            allowInserts.countDown();
            jdbc.update("DELETE FROM media_credentials WHERE camera_id = ?", cameraId);
        }

    }

    @Test
    void concurrentActivationSerializesCameraActionScopeInPostgres() throws Exception {
        DriverManagerDataSource dataSource = dataSource();
        JdbcTemplate jdbc = new JdbcTemplate(dataSource);
        MediaCredentialRepository repository = new MediaCredentialRepository(jdbc);
        TransactionTemplate transactions = new TransactionTemplate(new DataSourceTransactionManager(dataSource));

        UUID cameraId = UUID.randomUUID();
        UUID tenantId = UUID.randomUUID();
        UUID currentId = UUID.randomUUID();
        UUID firstNextId = UUID.randomUUID();
        UUID secondNextId = UUID.randomUUID();
        Instant now = Instant.now();
        repository.create(record(currentId, cameraId, tenantId, 1, MediaCredentialState.ACTIVE, now));
        repository.create(record(firstNextId, cameraId, tenantId, 2, MediaCredentialState.PREPARED, now));
        repository.create(record(secondNextId, cameraId, tenantId, 3, MediaCredentialState.PREPARED, now));

        CameraClient cameras = mock(CameraClient.class);
        when(cameras.ownership(cameraId)).thenReturn(new CameraOwnershipDto(cameraId, tenantId, "ACTIVE"));
        MediaCredentialService service = service(repository, cameras);

        CountDownLatch firstOwnsScope = new CountDownLatch(1);
        CountDownLatch allowFirstActivation = new CountDownLatch(1);
        CountDownLatch secondAttemptingScope = new CountDownLatch(1);
        try (var executor = Executors.newFixedThreadPool(2)) {
            var first = executor.submit(() -> activateWithScopeLock(transactions, repository, service,
                    cameraId, firstNextId, firstOwnsScope, allowFirstActivation, null));
            assertTrue(firstOwnsScope.await(5, TimeUnit.SECONDS));
            var second = executor.submit(() -> activateWithScopeLock(transactions, repository, service,
                    cameraId, secondNextId, null, null, secondAttemptingScope));
            assertTrue(secondAttemptingScope.await(5, TimeUnit.SECONDS));
            Thread.sleep(150);
            allowFirstActivation.countDown();
            assertTrue(first.get(10, TimeUnit.SECONDS));
            assertFalse(second.get(10, TimeUnit.SECONDS));

            assertEquals(1, jdbc.queryForObject("SELECT count(*) FROM media_credentials WHERE camera_id = ? AND state = 'ACTIVE'",
                    Integer.class, cameraId));
            assertEquals(1, jdbc.queryForObject("SELECT count(*) FROM media_credentials WHERE camera_id = ? AND state = 'OVERLAP'",
                    Integer.class, cameraId));
            assertEquals(1, jdbc.queryForObject("SELECT count(*) FROM media_credentials WHERE camera_id = ? AND state = 'PREPARED'",
                    Integer.class, cameraId));
        } finally {
            allowFirstActivation.countDown();
            jdbc.update("DELETE FROM media_credentials WHERE camera_id = ?", cameraId);
        }
    }

    private static DriverManagerDataSource dataSource() {
        return new DriverManagerDataSource(System.getenv("MEDIA_CREDENTIAL_PG_URL"),
                System.getenv().getOrDefault("MEDIA_CREDENTIAL_PG_USER", "stream_runtime"),
                System.getenv().getOrDefault("MEDIA_CREDENTIAL_PG_PASSWORD", ""));
    }

    private static MediaCredentialService service(MediaCredentialRepository repository, CameraClient cameras) {
        MediaCredentialProperties properties = new MediaCredentialProperties();
        properties.setEncryptionKey(java.util.Base64.getEncoder().encodeToString(new byte[32]));
        return new MediaCredentialService(repository, cameras, new MediaCredentialCrypto(properties),
                java.time.Clock.systemUTC());
    }

    private static boolean issue(TransactionTemplate transactions, MediaCredentialService service, UUID cameraId) {
        try {
            return transactions.execute(status -> {
                service.issue(cameraId, MediaCredentialAction.PUBLISH, Instant.now().plusSeconds(300), "acceptance");
                return true;
            });
        } catch (RuntimeException conflict) {
            return false;
        }
    }

    private static boolean prepareRotation(TransactionTemplate transactions, MediaCredentialService service,
                                           UUID cameraId, CountDownLatch ready, CountDownLatch proceed)
            throws InterruptedException {
        ready.countDown();
        await(proceed);
        try {
            transactions.execute(status -> service.prepareRotation(cameraId, MediaCredentialAction.PUBLISH, "rotation-acceptance"));
            return true;
        } catch (RuntimeException conflict) {
            return false;
        }
    }

    private static IssuedMediaCredential resolve(TransactionTemplate transactions, MediaCredentialService service,
                                                 UUID cameraId, CountDownLatch ready, CountDownLatch proceed)
            throws InterruptedException {
        ready.countDown();
        await(proceed);
        return transactions.execute(status -> service.resolveOrCreateActive(cameraId, MediaCredentialAction.PUBLISH));
    }

    private static void await(CountDownLatch latch) throws InterruptedException {
        if (!latch.await(5, TimeUnit.SECONDS)) throw new IllegalStateException("acceptance timeout");
    }

    private static boolean activateWithScopeLock(TransactionTemplate transactions,
                                                  MediaCredentialRepository repository,
                                                  MediaCredentialService service, UUID cameraId,
                                                  UUID credentialId, CountDownLatch ownsScope,
                                                  CountDownLatch continueActivation,
                                                  CountDownLatch attemptingScope) {
        try {
            transactions.executeWithoutResult(status -> {
                if (attemptingScope != null) attemptingScope.countDown();
                repository.lockScope(cameraId, MediaCredentialAction.PUBLISH);
                if (ownsScope != null) ownsScope.countDown();
                if (continueActivation != null) {
                    try {
                        if (!continueActivation.await(5, TimeUnit.SECONDS)) throw new IllegalStateException("acceptance timeout");
                    } catch (InterruptedException interrupted) {
                        Thread.currentThread().interrupt();
                        throw new IllegalStateException("acceptance interrupted");
                    }
                }
                service.activate(credentialId, Instant.now().plusSeconds(60), "postgres-acceptance");
            });
            return true;
        } catch (RuntimeException rejected) {
            return false;
        }
    }

    private static MediaCredentialRecord record(UUID id, UUID cameraId, UUID tenantId,
                                                int generation, MediaCredentialState state, Instant now) {
        byte[] hash = new byte[32];
        Arrays.fill(hash, (byte) generation);
        return new MediaCredentialRecord(id, cameraId, tenantId, MediaCredentialAction.PUBLISH, generation,
                hash, new byte[12], new byte[] {(byte) generation}, state, now, "acceptance", "acceptance",
                state == MediaCredentialState.ACTIVE ? now : null, null, null, null, null, null, now);
    }
}
