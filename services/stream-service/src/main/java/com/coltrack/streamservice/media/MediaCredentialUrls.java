package com.coltrack.streamservice.media;

import java.net.URI;
import java.net.URISyntaxException;
import java.util.UUID;

/** Builds RTSP client URLs only from a credential bound to the requested persisted resource/action. */
public final class MediaCredentialUrls {
    private MediaCredentialUrls() {}

    public static String forResource(String baseUrl, UUID tenantId, UUID cameraId,
                                     MediaCredentialAction action, IssuedMediaCredential credential) {
        String expectedPath = MediaPath.canonical(tenantId, cameraId);
        if (credential == null || !cameraId.equals(credential.cameraId())
                || !tenantId.equals(credential.tenantId()) || action != credential.action()
                || !expectedPath.equals(credential.canonicalPath()) || credential.secret() == null) {
            throw new IllegalArgumentException("Media credential scope does not match the persisted resource");
        }
        try {
            URI base = URI.create(baseUrl);
            if (!"rtsp".equalsIgnoreCase(base.getScheme()) || base.getHost() == null
                    || base.getRawUserInfo() != null || base.getRawQuery() != null || base.getRawFragment() != null
                    || (base.getRawPath() != null && !base.getRawPath().isEmpty() && !"/".equals(base.getRawPath()))) {
                throw new IllegalArgumentException("Invalid MediaMTX RTSP base URL");
            }
            return new URI(base.getScheme(), credential.credentialId() + ":" + credential.secret(),
                    base.getHost(), base.getPort(), "/" + expectedPath, null, null).toASCIIString();
        } catch (URISyntaxException | NullPointerException invalid) {
            throw new IllegalArgumentException("Invalid MediaMTX RTSP base URL");
        }
    }
}
