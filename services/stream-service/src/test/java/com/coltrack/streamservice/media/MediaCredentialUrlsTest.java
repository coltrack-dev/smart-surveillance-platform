package com.coltrack.streamservice.media;

import org.junit.jupiter.api.Test;

import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;

class MediaCredentialUrlsTest {
    @Test
    void buildsSeparateActionBoundUrlsForThePersistedResource() {
        UUID tenant = UUID.randomUUID();
        UUID camera = UUID.randomUUID();
        IssuedMediaCredential publish = credential(tenant, camera, MediaCredentialAction.PUBLISH, "publish-value");
        IssuedMediaCredential read = credential(tenant, camera, MediaCredentialAction.READ, "read-value");

        String publishUrl = MediaCredentialUrls.forResource("rtsp://mediamtx:8554", tenant, camera,
                MediaCredentialAction.PUBLISH, publish);
        String readUrl = MediaCredentialUrls.forResource("rtsp://mediamtx:8554", tenant, camera,
                MediaCredentialAction.READ, read);

        assertTrue(publishUrl.startsWith("rtsp://" + publish.credentialId() + ":publish-value@mediamtx:8554/"));
        assertTrue(readUrl.startsWith("rtsp://" + read.credentialId() + ":read-value@mediamtx:8554/"));
        assertTrue(publishUrl.endsWith("/" + tenant + "/" + camera));
        assertFalse(publishUrl.equals(readUrl));
    }

    @Test
    void rejectsWrongTenantCameraActionAndCallerAuthenticatedBase() {
        UUID tenant = UUID.randomUUID();
        UUID camera = UUID.randomUUID();
        IssuedMediaCredential publish = credential(tenant, camera, MediaCredentialAction.PUBLISH, "secret");
        assertThrows(IllegalArgumentException.class, () -> MediaCredentialUrls.forResource(
                "rtsp://mediamtx:8554", UUID.randomUUID(), camera, MediaCredentialAction.PUBLISH, publish));
        assertThrows(IllegalArgumentException.class, () -> MediaCredentialUrls.forResource(
                "rtsp://mediamtx:8554", tenant, camera, MediaCredentialAction.READ, publish));
        assertThrows(IllegalArgumentException.class, () -> MediaCredentialUrls.forResource(
                "rtsp://shared:secret@mediamtx:8554", tenant, camera, MediaCredentialAction.PUBLISH, publish));
    }

    private static IssuedMediaCredential credential(UUID tenant, UUID camera, MediaCredentialAction action, String secret) {
        return new IssuedMediaCredential(UUID.randomUUID(), camera, tenant, action, 1,
                MediaPath.canonical(tenant, camera), secret);
    }
}
