package com.coltrack.streamservice.media;

import com.fasterxml.jackson.annotation.JsonIgnoreType;
import com.fasterxml.jackson.databind.annotation.JsonSerialize;
import com.fasterxml.jackson.databind.ser.std.ToStringSerializer;
import java.time.Instant;
import java.util.UUID;

@JsonIgnoreType
@JsonSerialize(using = ToStringSerializer.class)
public record MediaCredentialRecord(
        UUID credentialId,
        UUID cameraId,
        UUID tenantId,
        MediaCredentialAction action,
        int generation,
        byte[] secretHash,
        byte[] secretNonce,
        byte[] secretCiphertext,
        MediaCredentialState state,
        Instant createdAt,
        String createdBy,
        String updatedBy,
        Instant activatedAt,
        Instant expiresAt,
        Instant retirementAt,
        Instant retiredAt,
        Instant expiredAt,
        Instant revokedAt,
        Instant updatedAt) {

    public MediaCredentialRecord {
        secretHash = secretHash.clone();
        secretNonce = secretNonce.clone();
        secretCiphertext = secretCiphertext.clone();
    }

    @Override public byte[] secretHash() { return secretHash.clone(); }
    @Override public byte[] secretNonce() { return secretNonce.clone(); }
    @Override public byte[] secretCiphertext() { return secretCiphertext.clone(); }

    public String canonicalPath() {
        return tenantId + "/" + cameraId;
    }

    @Override
    public String toString() {
        return "MediaCredentialRecord[credentialId=" + credentialId + ", cameraId=" + cameraId
                + ", tenantId=" + tenantId + ", action=" + action + ", generation=" + generation
                + ", state=" + state + ", secretMaterial=<redacted>]";
    }
}
