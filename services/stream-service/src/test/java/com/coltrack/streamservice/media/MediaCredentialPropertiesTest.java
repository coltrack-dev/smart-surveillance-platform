package com.coltrack.streamservice.media;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

class MediaCredentialPropertiesTest {
    @Test
    void defaultsToCompatibleInternalMode() {
        MediaCredentialProperties properties = new MediaCredentialProperties();
        properties.validate();
        assertFalse(properties.isScoped());
    }

    @Test
    void scopedModeRequiresEncryptionAndCallbackPeerConfiguration() {
        MediaCredentialProperties properties = new MediaCredentialProperties();
        properties.setMode("scoped");
        assertThrows(IllegalStateException.class, properties::validate);
        properties.setEncryptionKey(java.util.Base64.getEncoder().encodeToString(new byte[32]));
        properties.setCallbackPeerAddress("10.0.0.2");
        properties.setMediaMtxAuthMethod("http");
        assertDoesNotThrow(properties::validate);
        assertTrue(properties.isScoped());
    }

    @Test
    void unknownModeIsRejected() {
        MediaCredentialProperties properties = new MediaCredentialProperties();
        properties.setMode("fallback");
        assertThrows(IllegalStateException.class, properties::validate);
    }

    @Test
    void scopedAndInternalModesRequireMatchingMediaMtxAuthentication() {
        MediaCredentialProperties properties = new MediaCredentialProperties();
        properties.validate();

        properties.setMode("scoped");
        properties.setEncryptionKey(java.util.Base64.getEncoder().encodeToString(new byte[32]));
        properties.setCallbackPeerAddress("10.0.0.2");
        assertThrows(IllegalStateException.class, properties::validate);
        properties.setMediaMtxAuthMethod("http");
        assertDoesNotThrow(properties::validate);

        properties.setMode("internal");
        properties.setMediaMtxAuthMethod("http");
        assertThrows(IllegalStateException.class, properties::validate);
    }
}
