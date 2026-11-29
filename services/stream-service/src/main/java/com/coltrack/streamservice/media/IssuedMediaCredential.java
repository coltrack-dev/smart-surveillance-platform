package com.coltrack.streamservice.media;

import com.fasterxml.jackson.annotation.JsonIgnore;
import java.util.UUID;

/** Secret-bearing result for trusted internal distribution only. */
public record IssuedMediaCredential(UUID credentialId, UUID cameraId, UUID tenantId,
                                   MediaCredentialAction action, int generation,
                                   String canonicalPath, @JsonIgnore String secret) {
    @Override
    public String toString() {
        return "IssuedMediaCredential[credentialId=" + credentialId + ", cameraId=" + cameraId
                + ", tenantId=" + tenantId + ", action=" + action + ", generation=" + generation
                + ", canonicalPath=" + canonicalPath + ", secret=<redacted>]";
    }
}
