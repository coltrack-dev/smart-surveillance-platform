package com.coltrack.streamservice.client;

import com.coltrack.streamservice.config.IngestAgentProperties;
import com.coltrack.streamservice.config.BroadcastProperties;
import com.coltrack.streamservice.media.MediaPath;
import lombok.extern.slf4j.Slf4j;
import org.springframework.http.HttpHeaders;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestClientResponseException;

import java.util.Arrays;
import java.util.Optional;
import java.util.UUID;
import java.net.URI;

/**
 * Checks the actual browser-facing HLS output produced by MediaMTX.
 */
@Slf4j
@Component
public class MediaHlsClient {

    private final RestClient restClient;
    private final BroadcastProperties broadcastProperties;

    public MediaHlsClient(
            RestClient.Builder builder,
            IngestAgentProperties properties,
            BroadcastProperties broadcastProperties
    ) {
        this.restClient = builder
                .baseUrl(properties.getInternalHlsBaseUrl())
                .build();
        this.broadcastProperties = broadcastProperties;
    }

    /**
     * A master playlist alone is not sufficient: hls.js also needs the media
     * playlist and at least one referenced segment to be available.
     */
    public boolean isReady(UUID cameraId) {
        return isReady(null, cameraId);
    }

    public boolean isReady(UUID persistedTenantId, UUID cameraId) {
        return isReady(persistedTenantId, cameraId, broadcastProperties.getMediaReadUsername(),
                broadcastProperties.getMediaReadPassword());
    }

    public boolean isReady(UUID persistedTenantId, UUID cameraId, String username, String password) {
        for (String path : MediaPath.readCandidates(persistedTenantId, cameraId)) {
            String master;
            try {
                master = getText("/" + path + "/index.m3u8", username, password);
            } catch (RestClientResponseException error) {
                // Only a missing canonical master selects the bounded UUID alias.
                if (error.getStatusCode().value() != 404) {
                    log.debug("MediaMTX HLS is not ready path={}: {}", path, error.getMessage());
                    return false;
                }
                continue;
            } catch (RestClientException error) {
                log.debug("MediaMTX HLS is not ready path={}: {}", path, error.getMessage());
                return false;
            }
            try {
                return isReadyAt(path, master, username, password);
            } catch (RestClientException error) {
                log.debug("MediaMTX HLS is not ready path={}: {}", path, error.getMessage());
                return false;
            }
        }
        return false;
    }

    private boolean isReadyAt(String mediaPath, String master, String username, String password) {
        String cameraPath = "/" + mediaPath + "/";
        Optional<String> mediaName = safeReference(master, ".m3u8");
        if (mediaName.isEmpty()) {
            return false;
        }

        String media = getText(cameraPath + mediaName.get(), username, password);
        Optional<String> segmentName = safeReference(media, ".ts", ".m4s");
        if (segmentName.isEmpty()) {
            return false;
        }

        // MediaMTX 1.13.x returns 404 for HEAD on an existing MPEG-TS
        // segment. A one-byte range GET validates the segment without
        // downloading it completely and matches the browser access path.
        restClient.get()
                .uri(cameraPath + segmentName.get())
                .header(HttpHeaders.RANGE, "bytes=0-0")
                .headers(headers -> headers.setBasicAuth(
                        username, password
                ))
                .retrieve()
                .toBodilessEntity();
        return true;
    }

    private String getText(String path, String username, String password) {
        return restClient.get()
                .uri(path)
                .headers(headers -> headers.setBasicAuth(
                        username, password
                ))
                .retrieve()
                .body(String.class);
    }

    /**
     * MediaMTX returns relative file references. Reject absolute URLs and path
     * traversal so playlist contents can never redirect this internal client.
     */
    static Optional<String> safeReference(String playlist, String... suffixes) {
        if (playlist == null) {
            return Optional.empty();
        }
        return Arrays.stream(playlist.split("\\R"))
                .map(String::trim)
                .filter(line -> !line.isEmpty() && !line.startsWith("#"))
                .filter(line -> isSafeReference(line, suffixes))
                .reduce((first, second) -> second);
    }

    private static boolean isSafeReference(String reference, String... suffixes) {
        try {
            URI uri = URI.create(reference);
            String path = uri.getPath(); // Decode escapes before traversal checks.
            return uri.getScheme() == null && uri.getRawAuthority() == null && path != null
                    && !path.startsWith("/") && !path.contains("..")
                    && Arrays.stream(suffixes).anyMatch(suffix -> path.toLowerCase().endsWith(suffix));
        } catch (IllegalArgumentException malformed) {
            return false;
        }
    }
}
