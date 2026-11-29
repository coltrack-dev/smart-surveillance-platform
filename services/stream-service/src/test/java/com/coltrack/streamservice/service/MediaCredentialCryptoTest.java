package com.coltrack.streamservice.service;

import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaCredentialProperties;
import com.coltrack.streamservice.media.MediaCredentialRecord;
import com.coltrack.streamservice.media.MediaCredentialState;
import com.coltrack.streamservice.media.IssuedMediaCredential;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;

import java.time.Instant;
import java.util.Base64;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;

class MediaCredentialCryptoTest {
    private static final Instant NOW = Instant.parse("2026-11-29T12:00:00Z");
    private final MediaCredentialProperties properties = properties();
    private final MediaCredentialCrypto crypto = new MediaCredentialCrypto(properties);

    @Test
    void generatedSecretIsDistinctFromIdentifierVerifiableAndEncryptedForTrustedRetrieval() {
        UUID id = UUID.randomUUID();
        UUID camera = UUID.randomUUID();
        UUID tenant = UUID.randomUUID();
        var material = crypto.generate(id, camera, tenant, MediaCredentialAction.PUBLISH, 1);
        var record = record(id, camera, tenant, MediaCredentialAction.PUBLISH, material);

        assertNotEquals(id.toString(), material.secret());
        assertEquals(43, material.secret().length());
        assertTrue(crypto.matches(record, material.secret()));
        assertFalse(crypto.matches(record, Base64.getUrlEncoder().withoutPadding().encodeToString(new byte[32])));
        assertEquals(material.secret(), crypto.decrypt(record));
        assertFalse(new String(record.secretCiphertext()).contains(material.secret()));
        assertFalse(record.toString().contains(material.secret()));
        assertFalse(material.toString().contains(material.secret()));
        var issued = new IssuedMediaCredential(id, camera, tenant, MediaCredentialAction.PUBLISH, 1,
                tenant + "/" + camera, material.secret());
        assertFalse(serialize(issued).contains(material.secret()));
        String serializedRecord = serialize(record);
        assertTrue(serializedRecord.contains("secretMaterial=<redacted>"));
        assertFalse(serializedRecord.contains("secretHash"));
    }

    @Test
    void encryptionIsBoundToCredentialResourceActionAndGeneration() {
        UUID id = UUID.randomUUID();
        UUID camera = UUID.randomUUID();
        UUID tenant = UUID.randomUUID();
        var material = crypto.generate(id, camera, tenant, MediaCredentialAction.READ, 3);
        var wrongScope = record(id, camera, UUID.randomUUID(), MediaCredentialAction.READ, material);

        assertThrows(IllegalStateException.class, () -> crypto.decrypt(wrongScope));
    }

    private MediaCredentialRecord record(UUID id, UUID camera, UUID tenant,
                                         MediaCredentialAction action, MediaCredentialCrypto.SecretMaterial secret) {
        return new MediaCredentialRecord(id, camera, tenant, action, 1, secret.hash(), secret.nonce(),
                secret.ciphertext(), MediaCredentialState.PREPARED, NOW, "test", "test",
                null, null, null, null, null, null, NOW);
    }

    static MediaCredentialProperties properties() {
        MediaCredentialProperties properties = new MediaCredentialProperties();
        properties.setEncryptionKey(Base64.getEncoder().encodeToString(new byte[32]));
        return properties;
    }

    private static String serialize(Object value) {
        try { return new ObjectMapper().writeValueAsString(value); }
        catch (Exception failure) { throw new AssertionError(failure); }
    }
}
