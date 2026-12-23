package com.coltrack.streamservice.client;

import com.coltrack.streamservice.media.MediaCredentialProperties;
import org.springframework.http.HttpHeaders;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;

import java.util.UUID;

/** Private MediaMTX 1.13.x Control API adapter; only saved callback connection IDs are queried. */
@Component
public class MediaMtxControlClient {
    private final RestClient client;
    private final MediaCredentialProperties properties;

    public MediaMtxControlClient(RestClient.Builder builder, MediaCredentialProperties properties) {
        this.client = builder.build();
        this.properties = properties;
    }

    public Connection findConnection(UUID connectionId) {
        try {
            return client.get().uri(api("/v3/rtspconns/get/" + connectionId))
                    .headers(this::authenticate).retrieve().body(Connection.class);
        } catch (HttpClientErrorException.NotFound gone) {
            return null;
        }
    }

    /** Returns true only after MediaMTX no longer reports the exact connection. */
    public boolean kickExactSession(UUID sessionId) {
        try {
            client.post().uri(api("/v3/rtspsessions/kick/" + sessionId))
                    .headers(this::authenticate).retrieve().toBodilessEntity();
        } catch (HttpClientErrorException.NotFound alreadyGone) {
            return true;
        }
        return !sessionExists(sessionId);
    }

    public boolean sessionExists(UUID sessionId) {
        try {
            client.get().uri(api("/v3/rtspsessions/get/" + sessionId))
                    .headers(this::authenticate).retrieve().toBodilessEntity();
            return true;
        } catch (HttpClientErrorException.NotFound gone) {
            return false;
        }
    }

    private String api(String path) {
        String base = properties.getControlApiUrl();
        if (base == null || base.isBlank() || properties.getControlApiUsername() == null
                || properties.getControlApiUsername().isBlank() || properties.getControlApiPassword() == null
                || properties.getControlApiPassword().isBlank()) {
            throw new IllegalStateException("Private MediaMTX Control API credentials are not configured");
        }
        return base.replaceAll("/+$", "") + path;
    }

    private void authenticate(HttpHeaders headers) {
        headers.setBasicAuth(properties.getControlApiUsername(), properties.getControlApiPassword());
    }

    public record Connection(UUID id, String created, String remoteAddr, String state, String transport,
                             String bytesReceived, String bytesSent, UUID session) {}
}
