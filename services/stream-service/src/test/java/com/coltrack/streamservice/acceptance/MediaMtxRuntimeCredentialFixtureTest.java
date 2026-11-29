package com.coltrack.streamservice.acceptance;

import com.coltrack.streamservice.client.CameraClient;
import com.coltrack.streamservice.media.IssuedMediaCredential;
import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaCredentialProperties;
import com.coltrack.streamservice.repository.MediaCredentialRepository;
import com.coltrack.streamservice.security.TenantWorkloadTokenService;
import com.coltrack.streamservice.service.MediaCredentialCrypto;
import com.coltrack.streamservice.service.MediaCredentialService;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.client.RestClient;

import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.PosixFilePermission;
import java.time.Instant;
import java.util.EnumSet;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;

/** Isolated runtime fixture provisioner; only synthetic IDs and secrets from /tmp are accepted. */
class MediaMtxRuntimeCredentialFixtureTest {
    @Test
    void provisionOrRevokeIsolatedRuntimeCredentials() throws Exception {
        DriverManagerDataSource dataSource = new DriverManagerDataSource();
        dataSource.setDriverClassName("org.postgresql.Driver");
        dataSource.setUrl(required("PHASE34E2_JDBC_URL"));
        dataSource.setUsername(required("PHASE34E2_DB_USER"));
        dataSource.setPassword(required("PHASE34E2_DB_PASSWORD"));
        JdbcTemplate jdbc = new JdbcTemplate(dataSource);
        DataSourceTransactionManager transactionManager = new DataSourceTransactionManager(dataSource);
        TransactionTemplate tx = new TransactionTemplate(transactionManager);
        TenantWorkloadTokenService tokens = new TenantWorkloadTokenService(
                required("PHASE34E2_INTERNAL_SECRET"), "oidc");
        CameraClient cameras = new CameraClient(
                RestClient.builder().baseUrl(required("PHASE34E2_CAMERA_URL")).build(), tokens);
        MediaCredentialProperties properties = new MediaCredentialProperties();
        properties.setEncryptionKey(required("PHASE34E2_ENCRYPTION_KEY"));
        MediaCredentialRepository repository = new MediaCredentialRepository(jdbc);
        MediaCredentialCrypto crypto = new MediaCredentialCrypto(properties);
        MediaCredentialService service = new MediaCredentialService(repository, cameras, crypto, java.time.Clock.systemUTC());

        if ("revoke".equals(System.getenv("PHASE34E2_FIXTURE_MODE"))) {
            UUID id = UUID.fromString(required("PHASE34E2_CREDENTIAL_ID"));
            tx.executeWithoutResult(status -> service.revoke(id, "phase34e2-runtime-acceptance"));
            assertEquals("REVOKED", jdbc.queryForObject(
                    "SELECT state FROM media_credentials WHERE credential_id = ?", String.class, id));
            return;
        }

        Map<String, Object> fixtures = new LinkedHashMap<>();
        provision(service, tx, fixtures, "a", UUID.fromString(required("PHASE34E2_CAMERA_A")),
                UUID.fromString(required("PHASE34E2_TENANT_A")));
        provision(service, tx, fixtures, "b", UUID.fromString(required("PHASE34E2_CAMERA_B")),
                UUID.fromString(required("PHASE34E2_TENANT_B")));
        Path target = Path.of(required("PHASE34E2_FIXTURE_FILE"));
        Files.writeString(target, new ObjectMapper().writeValueAsString(fixtures));
        Files.setPosixFilePermissions(target, EnumSet.of(PosixFilePermission.OWNER_READ, PosixFilePermission.OWNER_WRITE));
    }

    private static void provision(MediaCredentialService service, TransactionTemplate tx,
                                  Map<String, Object> fixtures, String label, UUID cameraId, UUID tenantId) {
        for (MediaCredentialAction action : MediaCredentialAction.values()) {
            IssuedMediaCredential credential = tx.execute(status -> service.issue(cameraId, action, null,
                    "phase34e2-runtime-acceptance"));
            if (credential == null || !tenantId.equals(credential.tenantId())) {
                throw new IllegalStateException("Synthetic ownership fixture was rejected");
            }
            tx.executeWithoutResult(status -> service.activate(credential.credentialId(), null,
                    "phase34e2-runtime-acceptance"));
            fixtures.put(label + "_" + action.name().toLowerCase(), Map.of(
                    "credentialId", credential.credentialId().toString(),
                    "secret", credential.secret(),
                    "path", credential.canonicalPath(),
                    "cameraId", credential.cameraId().toString(),
                    "tenantId", credential.tenantId().toString(),
                    "action", action.name()));
        }
    }

    private static String required(String key) {
        String value = System.getenv(key);
        if (value == null || value.isBlank()) throw new IllegalStateException("Missing isolated fixture setting: " + key);
        return value;
    }
}
