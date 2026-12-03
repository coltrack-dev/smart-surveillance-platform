package com.coltrack.streamservice.client;

import com.coltrack.streamservice.config.IngestAgentProperties;
import com.coltrack.streamservice.config.BroadcastProperties;
import com.coltrack.streamservice.config.HlsProxyProperties;
import com.coltrack.streamservice.media.MediaPath;
import com.coltrack.streamservice.media.BoundedHlsResponseReader;
import com.coltrack.streamservice.metrics.PlaybackTelemetry;
import lombok.extern.slf4j.Slf4j;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatusCode;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestClientResponseException;

import java.util.Arrays;
import java.util.Optional;
import java.util.UUID;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.net.SocketTimeoutException;
import java.net.http.HttpTimeoutException;

/**
 * Checks the actual browser-facing HLS output produced by MediaMTX.
 */
@Slf4j
@Component
public class MediaHlsClient {

    private final RestClient restClient;
    private final BroadcastProperties broadcastProperties;
    private final HlsProxyProperties hlsProxyProperties;
    private final PlaybackTelemetry telemetry;

    @Autowired
    public MediaHlsClient(
            RestClient.Builder builder,
            IngestAgentProperties properties,
            BroadcastProperties broadcastProperties,
            HlsProxyProperties hlsProxyProperties,
            PlaybackTelemetry telemetry
    ) {
        this.restClient = builder
                .baseUrl(properties.getInternalHlsBaseUrl())
                .build();
        this.broadcastProperties = broadcastProperties;
        this.hlsProxyProperties = hlsProxyProperties;
        this.telemetry = telemetry;
    }

    public MediaHlsClient(RestClient.Builder builder, IngestAgentProperties properties,
                          BroadcastProperties broadcastProperties) {
        this(builder, properties, broadcastProperties, new HlsProxyProperties(),
                new PlaybackTelemetry(new io.micrometer.core.instrument.simple.SimpleMeterRegistry()));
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
                    recordTimeout(error);
                    log.debug("MediaMTX HLS is not ready path={} status={}", path, error.getStatusCode().value());
                    return false;
                }
                continue;
            } catch (RestClientException error) {
                recordTimeout(error);
                log.debug("MediaMTX HLS is not ready path={}", path);
                return false;
            }
            try {
                return isReadyAt(path, master, username, password);
            } catch (RestClientException error) {
                recordTimeout(error);
                log.debug("MediaMTX HLS is not ready path={}", path);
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
                .exchange((request, response) -> {
                    requireSuccess(response.getStatusCode(), response.getHeaders());
                    try {
                        byte[] segment = BoundedHlsResponseReader.read(response,
                                hlsProxyProperties.getMaxMediaSegmentBytes());
                        if (segment.length == 0) {
                            telemetry.hlsUpstreamRejected(PlaybackTelemetry.UpstreamRejection.EMPTY_RESPONSE);
                            throw new RestClientException("Empty HLS segment response");
                        }
                        return segment.length;
                    } catch (BoundedHlsResponseReader.ResponseTooLargeException oversized) {
                        telemetry.hlsUpstreamRejected(PlaybackTelemetry.UpstreamRejection.OVERSIZED_RESPONSE);
                        throw new RestClientException("HLS response exceeded its configured size limit", oversized);
                    } catch (java.io.IOException readFailure) {
                        throw new RestClientException("HLS response could not be read", readFailure);
                    }
                });
        return true;
    }

    private String getText(String path, String username, String password) {
        return restClient.get()
                .uri(path)
                .headers(headers -> headers.setBasicAuth(
                        username, password
                ))
                .exchange((request, response) -> {
                    requireSuccess(response.getStatusCode(), response.getHeaders());
                    try {
                        byte[] bytes = BoundedHlsResponseReader.read(response, hlsProxyProperties.getMaxPlaylistBytes());
                        String playlist = StandardCharsets.UTF_8.newDecoder()
                                .onMalformedInput(java.nio.charset.CodingErrorAction.REPORT)
                                .onUnmappableCharacter(java.nio.charset.CodingErrorAction.REPORT)
                                .decode(java.nio.ByteBuffer.wrap(bytes)).toString();
                        if (!playlist.startsWith("#EXTM3U")) {
                            telemetry.hlsUpstreamRejected(PlaybackTelemetry.UpstreamRejection.MALFORMED_PLAYLIST);
                            throw new RestClientException("Malformed HLS playlist");
                        }
                        return playlist;
                    } catch (BoundedHlsResponseReader.ResponseTooLargeException oversized) {
                        telemetry.hlsUpstreamRejected(PlaybackTelemetry.UpstreamRejection.OVERSIZED_RESPONSE);
                        throw new RestClientException("HLS playlist exceeded its configured size limit", oversized);
                    } catch (java.nio.charset.CharacterCodingException malformed) {
                        telemetry.hlsUpstreamRejected(PlaybackTelemetry.UpstreamRejection.MALFORMED_PLAYLIST);
                        throw new RestClientException("Malformed HLS playlist", malformed);
                    } catch (java.io.IOException readFailure) {
                        throw new RestClientException("HLS playlist could not be read", readFailure);
                    }
                });
    }

    private static void requireSuccess(HttpStatusCode status, org.springframework.http.HttpHeaders headers) {
        if (!status.is2xxSuccessful()) {
            throw new org.springframework.web.client.RestClientResponseException(
                    "HLS upstream returned a non-success response", status, status.toString(),
                    headers, new byte[0], StandardCharsets.UTF_8);
        }
    }

    private void recordTimeout(Throwable error) {
        for (Throwable cause = error; cause != null; cause = cause.getCause()) {
            if (cause instanceof HttpTimeoutException || cause instanceof SocketTimeoutException
                    || cause instanceof java.util.concurrent.TimeoutException) {
                telemetry.hlsUpstreamTimeout();
                return;
            }
        }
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
