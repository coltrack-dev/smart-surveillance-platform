package com.coltrack.streamservice.service;

import com.fasterxml.jackson.annotation.JsonIgnoreType;
import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaCredentialProperties;
import com.coltrack.streamservice.media.MediaCredentialRecord;
import org.springframework.stereotype.Component;
import org.springframework.beans.factory.annotation.Autowired;

import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Arrays;
import java.util.Base64;
import java.util.UUID;

@Component
public class MediaCredentialCrypto {
    private static final int SECRET_BYTES = 32;
    private static final int NONCE_BYTES = 12;
    private static final int GCM_TAG_BITS = 128;

    private final MediaCredentialProperties properties;
    private final SecureRandom random;

    @Autowired
    public MediaCredentialCrypto(MediaCredentialProperties properties) {
        this(properties, new SecureRandom());
    }

    MediaCredentialCrypto(MediaCredentialProperties properties, SecureRandom random) {
        this.properties = properties;
        this.random = random;
    }

    public SecretMaterial generate(UUID credentialId, UUID cameraId, UUID tenantId,
                                   MediaCredentialAction action, int generation) {
        byte[] rawSecret = new byte[SECRET_BYTES];
        byte[] nonce = new byte[NONCE_BYTES];
        random.nextBytes(rawSecret);
        random.nextBytes(nonce);
        try {
            String secret = Base64.getUrlEncoder().withoutPadding().encodeToString(rawSecret);
            byte[] hash = sha256(rawSecret);
            byte[] encrypted = crypt(Cipher.ENCRYPT_MODE, nonce, aad(credentialId, cameraId, tenantId, action, generation),
                    secret.getBytes(StandardCharsets.US_ASCII));
            return new SecretMaterial(secret, hash, nonce, encrypted);
        } finally {
            Arrays.fill(rawSecret, (byte) 0);
        }
    }

    public boolean matches(MediaCredentialRecord record, String presentedSecret) {
        byte[] decoded = decodeSecret(presentedSecret);
        if (decoded == null) return false;
        byte[] computedHash = null;
        try {
            computedHash = sha256(decoded);
            return MessageDigest.isEqual(record.secretHash(), computedHash);
        } finally {
            Arrays.fill(decoded, (byte) 0);
            if (computedHash != null) Arrays.fill(computedHash, (byte) 0);
        }
    }

    public String decrypt(MediaCredentialRecord record) {
        byte[] plaintext = crypt(Cipher.DECRYPT_MODE, record.secretNonce(),
                aad(record.credentialId(), record.cameraId(), record.tenantId(), record.action(), record.generation()),
                record.secretCiphertext());
        try {
            return new String(plaintext, StandardCharsets.US_ASCII);
        } finally {
            Arrays.fill(plaintext, (byte) 0);
        }
    }

    private byte[] crypt(int mode, byte[] nonce, byte[] aad, byte[] input) {
        try {
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            byte[] material = key();
            try {
                cipher.init(mode, new SecretKeySpec(material, "AES"), new GCMParameterSpec(GCM_TAG_BITS, nonce));
            } finally {
                Arrays.fill(material, (byte) 0);
            }
            cipher.updateAAD(aad);
            return cipher.doFinal(input);
        } catch (Exception failure) {
            throw new IllegalStateException("Media credential cryptographic operation failed");
        }
    }

    private byte[] key() {
        try {
            byte[] key = Base64.getDecoder().decode(properties.getEncryptionKey());
            if (key.length != 32) throw new IllegalStateException("Media credential encryption key must be 32 bytes");
            return key;
        } catch (RuntimeException failure) {
            throw new IllegalStateException("Media credential encryption key is unavailable or invalid");
        }
    }

    private static byte[] decodeSecret(String value) {
        if (value == null || value.length() != 43) return null;
        try {
            byte[] decoded = Base64.getUrlDecoder().decode(value);
            if (decoded.length != SECRET_BYTES
                    || !Base64.getUrlEncoder().withoutPadding().encodeToString(decoded).equals(value)) {
                Arrays.fill(decoded, (byte) 0);
                return null;
            }
            return decoded;
        } catch (IllegalArgumentException invalid) {
            return null;
        }
    }

    private static byte[] sha256(byte[] value) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(value);
        } catch (Exception impossible) {
            throw new IllegalStateException("SHA-256 is unavailable");
        }
    }

    private static byte[] aad(UUID credentialId, UUID cameraId, UUID tenantId,
                              MediaCredentialAction action, int generation) {
        return (credentialId + ":" + cameraId + ":" + tenantId + ":" + action + ":" + generation)
                .getBytes(StandardCharsets.US_ASCII);
    }

    @JsonIgnoreType
    @JsonSerialize(using = ToStringSerializer.class)
    public record SecretMaterial(String secret, byte[] hash, byte[] nonce, byte[] ciphertext) {
        public SecretMaterial {
            hash = hash.clone(); nonce = nonce.clone(); ciphertext = ciphertext.clone();
        }
        @Override public byte[] hash() { return hash.clone(); }
        @Override public byte[] nonce() { return nonce.clone(); }
        @Override public byte[] ciphertext() { return ciphertext.clone(); }
        @Override public String toString() { return "SecretMaterial[secret=<redacted>, encryptedMaterial=<redacted>]"; }
    }
}
