package com.coltrack.streamservice.controller;

import com.coltrack.streamservice.config.BroadcastProperties;
import com.coltrack.streamservice.config.HlsProxyProperties;
import com.coltrack.streamservice.media.BoundedHlsResponseReader;
import com.coltrack.streamservice.metrics.PlaybackTelemetry;
import com.coltrack.streamservice.metrics.PlaybackDeliveryTracker;
import com.coltrack.streamservice.security.BroadcastRateLimiter;
import com.coltrack.streamservice.service.BroadcastService;
import com.coltrack.streamservice.service.ViewerSessionService;
import com.coltrack.streamservice.media.MediaPath;
import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaCredentialProperties;
import com.coltrack.streamservice.service.MediaCredentialService;
import com.coltrack.streamservice.media.IssuedMediaCredential;
import com.coltrack.identity.security.AuthenticatedPrincipal;
import com.coltrack.identity.security.TenantAuthorization;
import com.coltrack.identity.security.TenantContext;
import com.coltrack.identity.quota.TenantQuotaGuard;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatusCode;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.client.RestClient;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.beans.factory.annotation.Value;

import jakarta.servlet.http.HttpServletRequest;
import java.nio.charset.StandardCharsets;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.CodingErrorAction;
import java.net.SocketTimeoutException;
import java.net.http.HttpTimeoutException;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.Semaphore;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

@RestController
public class BroadcastPlaybackController {
    public static final String DELIVERY_TENANT_HEADER = "X-Streaming-Tenant-ID";
    public static final String DELIVERY_CAMERA_HEADER = "X-Streaming-Camera-ID";
    private static final Pattern URI_ATTRIBUTE = Pattern.compile("(?i)(?<![A-Za-z0-9_-])URI\\s*=\\s*\"([^\"]*)\"");
    private static final Pattern URI_ATTRIBUTE_MARKER = Pattern.compile("(?i)(?<![A-Za-z0-9_-])URI\\s*=");
    private static final Pattern SAFE_REFERENCE = Pattern.compile("[A-Za-z0-9_-][A-Za-z0-9._-]{0,179}");
    private final Semaphore playbackSlots;
    private final BroadcastService broadcastService;
    private final BroadcastProperties properties;
    private final BroadcastRateLimiter rateLimiter;
    private final RestClient.Builder restClientBuilder;
    private final TenantAuthorization tenantAuthorization;
    private final MediaCredentialProperties mediaCredentialProperties;
    private final MediaCredentialService mediaCredentialService;
    private final HlsProxyProperties hlsProxyProperties;
    private final PlaybackTelemetry telemetry;
    private final PlaybackDeliveryTracker deliveryTracker;
    @Value("${app.security.mode:legacy}")
    private String securityMode;

    @Autowired
    public BroadcastPlaybackController(BroadcastService broadcastService, BroadcastProperties properties,
                                       BroadcastRateLimiter rateLimiter,
                                       @Qualifier("broadcastPlaybackRestClientBuilder") RestClient.Builder restClientBuilder,
                                       TenantAuthorization tenantAuthorization,
                                       MediaCredentialProperties mediaCredentialProperties,
                                       MediaCredentialService mediaCredentialService,
                                       HlsProxyProperties hlsProxyProperties,
                                       PlaybackTelemetry telemetry,
                                       PlaybackDeliveryTracker deliveryTracker) {
        this.broadcastService = broadcastService;
        this.properties = properties;
        this.rateLimiter = rateLimiter;
        this.restClientBuilder = restClientBuilder;
        this.tenantAuthorization = tenantAuthorization;
        this.mediaCredentialProperties = mediaCredentialProperties;
        this.mediaCredentialService = mediaCredentialService;
        this.hlsProxyProperties = hlsProxyProperties;
        this.telemetry = telemetry;
        this.deliveryTracker = deliveryTracker;
        this.playbackSlots = new Semaphore(hlsProxyProperties.getMaxConcurrentRequests());
    }

    public BroadcastPlaybackController(BroadcastService broadcastService, BroadcastProperties properties,
                                       BroadcastRateLimiter rateLimiter,
                                       @Qualifier("broadcastPlaybackRestClientBuilder") RestClient.Builder restClientBuilder,
                                       TenantAuthorization tenantAuthorization,
                                       MediaCredentialProperties mediaCredentialProperties,
                                       MediaCredentialService mediaCredentialService,
                                       HlsProxyProperties hlsProxyProperties,
                                       PlaybackTelemetry telemetry) {
        this(broadcastService, properties, rateLimiter, restClientBuilder, tenantAuthorization,
                mediaCredentialProperties, mediaCredentialService, hlsProxyProperties, telemetry, null);
    }

    public BroadcastPlaybackController(BroadcastService broadcastService, BroadcastProperties properties,
                                       BroadcastRateLimiter rateLimiter,
                                       RestClient.Builder restClientBuilder, TenantAuthorization tenantAuthorization,
                                       MediaCredentialProperties mediaCredentialProperties,
                                       MediaCredentialService mediaCredentialService) {
        this(broadcastService, properties, rateLimiter, restClientBuilder, tenantAuthorization,
                mediaCredentialProperties, mediaCredentialService, new HlsProxyProperties(),
                new PlaybackTelemetry(new io.micrometer.core.instrument.simple.SimpleMeterRegistry()), null);
    }

    public BroadcastPlaybackController(BroadcastService broadcastService, BroadcastProperties properties,
                                       BroadcastRateLimiter rateLimiter, RestClient.Builder restClientBuilder,
                                       TenantAuthorization tenantAuthorization) {
        this(broadcastService, properties, rateLimiter, restClientBuilder, tenantAuthorization,
                new MediaCredentialProperties(), null);
    }

    @GetMapping("/api/playback/{publicId}/token")
    public BroadcastService.PlaybackToken issueToken(@PathVariable UUID publicId, HttpServletRequest request,
                                                     @AuthenticationPrincipal Jwt jwt,
                                                     @RequestHeader(value = "X-Tenant-ID", required = false) UUID selectedTenant) {
        checkRateLimit("token:", request);
        if ("oidc".equalsIgnoreCase(securityMode))
            throw new ResponseStatusException(HttpStatus.GONE, "Use persistent viewer session admission");
        if (jwt == null || selectedTenant == null) return broadcastService.playbackToken(publicId);
        try {
            TenantContext context = tenantAuthorization.require(principal(jwt), selectedTenant, "playback.view");
            return broadcastService.playbackToken(publicId, context);
        } catch (TenantAuthorization.TenantMembershipRequiredException | TenantAuthorization.TenantPermissionDeniedException e) {
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "Authentication required");
        }
    }

    @PostMapping("/api/playback/{publicId}/session")
    public Object admitSession(@PathVariable UUID publicId, @RequestBody(required = false) SessionRequest body,
                               HttpServletRequest request, @AuthenticationPrincipal Jwt jwt,
                               @RequestHeader(value = "X-Tenant-ID", required = false) UUID selectedTenant) {
        checkRateLimit("session:", request);
        if (!"oidc".equalsIgnoreCase(securityMode)) {
            BroadcastService.PlaybackToken token = broadcastService.playbackToken(publicId);
            return new LegacySession(token.expiresAt(), token.token(), token.playlistUrl());
        }
        if (body == null || body.credential() == null)
            throw new ViewerSessionService.InvalidSessionCredentialException();
        AuthenticatedPrincipal viewer = jwt == null ? null : principal(jwt);
        return broadcastService.playbackSession(publicId, body.credential(), viewer, selectedTenant);
    }

    @DeleteMapping("/api/playback/{publicId}/session")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void releaseSession(@PathVariable UUID publicId, @RequestBody(required = false) SessionRequest body,
                               HttpServletRequest request) {
        checkRateLimit("session-release:", request);
        if (body != null && body.credential() != null)
            broadcastService.releasePlaybackSession(publicId, body.credential());
    }

    @GetMapping("/broadcast-play/{publicId}/{fileName}")
    public ResponseEntity<byte[]> file(@PathVariable UUID publicId, @PathVariable String fileName,
                                       @RequestParam String token, HttpServletRequest request) {
        String mediaKind = mediaKind(fileName);
        BroadcastService.PlaybackAuthorization authorization = null;
        try {
            checkRateLimit("media:", request);
            authorization = deliveryTracker == null
                    ? new BroadcastService.PlaybackAuthorization(
                            broadcastService.authorizePlayback(publicId, token, Instant.now()), null)
                    : broadcastService.authorizePlaybackRequest(publicId, token, Instant.now());
            var broadcast = authorization.broadcast();
            if (!safeFileName(fileName)) throw new ResponseStatusException(HttpStatus.NOT_FOUND);
            if (!playbackSlots.tryAcquire()) {
                telemetry.hlsUpstreamSaturated();
                throw new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS);
            }
            byte[] body;
            long upstreamStarted = System.nanoTime();
            try {
                body = fetchAuthorizedMedia(broadcast, fileName, resolveReadCredentials(broadcast));
            } catch (ResponseStatusException error) {
                throw error;
            } catch (Exception error) {
                if (isTimeout(error) || elapsedAtResponseDeadline(upstreamStarted)) {
                    telemetry.hlsUpstreamTimeout();
                    throw new ResponseStatusException(HttpStatus.GATEWAY_TIMEOUT,
                            "Live media request timed out");
                }
                throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Live media is temporarily unavailable");
            } finally {
                playbackSlots.release();
            }
            if (body == null) throw new ResponseStatusException(HttpStatus.NOT_FOUND);

            MediaType contentType = fileName.endsWith(".m3u8")
                    ? MediaType.parseMediaType("application/vnd.apple.mpegurl")
                    : fileName.endsWith(".ts") ? MediaType.parseMediaType("video/mp2t")
                    : MediaType.APPLICATION_OCTET_STREAM;
            if (fileName.endsWith(".m3u8")) {
                String playlist;
                try {
                    playlist = StandardCharsets.UTF_8.newDecoder()
                            .onMalformedInput(CodingErrorAction.REPORT)
                            .onUnmappableCharacter(CodingErrorAction.REPORT)
                            .decode(ByteBuffer.wrap(body)).toString();
                } catch (CharacterCodingException malformed) {
                    telemetry.hlsUpstreamRejected(PlaybackTelemetry.UpstreamRejection.MALFORMED_PLAYLIST);
                    throw new ResponseStatusException(HttpStatus.BAD_GATEWAY, "HLS upstream playlist is malformed");
                }
                if (!playlist.startsWith("#EXTM3U")) {
                    telemetry.hlsUpstreamRejected(PlaybackTelemetry.UpstreamRejection.MALFORMED_PLAYLIST);
                    throw new ResponseStatusException(HttpStatus.BAD_GATEWAY, "HLS upstream playlist is malformed");
                }
                body = rewritePlaylist(playlist, publicId, token).getBytes(StandardCharsets.UTF_8);
                if (body.length > hlsProxyProperties.getMaxPlaylistBytes()) {
                    telemetry.hlsUpstreamRejected(PlaybackTelemetry.UpstreamRejection.OVERSIZED_RESPONSE);
                    throw new ResponseStatusException(HttpStatus.BAD_GATEWAY,
                            "Rewritten HLS playlist exceeds the configured size limit");
                }
            }
            telemetry.deliveryRequest(mediaKind, "success", broadcast.tenantId(), broadcast.cameraId());
            telemetry.applicationServedBytes(mediaKind, body.length, broadcast.tenantId(), broadcast.cameraId());
            if ("segment".equals(mediaKind) && body.length > 0
                    && authorization.sessionId() != null && deliveryTracker != null)
                safelyRecordSegment(authorization.sessionId(), broadcast.tenantId(), broadcast.cameraId());
            ResponseEntity.BodyBuilder response = ResponseEntity.ok()
                    .contentType(contentType)
                    .cacheControl(CacheControl.noStore())
                    .header("X-Content-Type-Options", "nosniff")
                    .header("Referrer-Policy", "no-referrer");
            // Only emit trusted attribution when the persisted Broadcast has a complete identity.
            // Legacy Surveillance playback may be authorized without tenant attribution; missing
            // telemetry metadata must not turn that successful response into a NullPointerException.
            if (broadcast.tenantId() != null && broadcast.cameraId() != null) {
                response.header(DELIVERY_TENANT_HEADER, broadcast.tenantId().toString());
                response.header(DELIVERY_CAMERA_HEADER, broadcast.cameraId().toString());
            }
            return response.body(body);
        } catch (RuntimeException failure) {
            String outcome = requestOutcome(failure);
            UUID tenantId = authorization == null ? null : authorization.broadcast().tenantId();
            UUID cameraId = authorization == null ? null : authorization.broadcast().cameraId();
            telemetry.deliveryRequest(mediaKind, outcome, tenantId, cameraId);
            telemetry.deliveryError(mediaKind, errorReason(failure), tenantId, cameraId);
            throw failure;
        }
    }

    private static String mediaKind(String fileName) {
        if (fileName == null) return "other";
        if (fileName.endsWith(".m3u8")) return "playlist";
        return fileName.matches("(?i).+\\.(ts|m4s|mp4|m4v|aac|mp3)$") ? "segment" : "other";
    }

    private void safelyRecordSegment(UUID sessionId, UUID tenantId, UUID cameraId) {
        try { deliveryTracker.segmentServed(sessionId, tenantId, cameraId); }
        catch (RuntimeException telemetryFailure) { telemetry.telemetryFailure(); }
    }

    private static String requestOutcome(RuntimeException failure) {
        if (failure instanceof BroadcastService.PrivateBroadcastException) return "denied";
        if (failure instanceof BroadcastService.BroadcastNotFoundException) return "not_found";
        if (failure instanceof ResponseStatusException response) {
            int status = response.getStatusCode().value();
            if (status == 401 || status == 403 || status == 410) return "denied";
            if (status == 404) return "not_found";
            if (status == 429) return "throttled";
            return "upstream_error";
        }
        return "internal_error";
    }

    private static String errorReason(RuntimeException failure) {
        return switch (requestOutcome(failure)) {
            case "denied" -> "denied";
            case "not_found" -> "not_found";
            case "throttled" -> "throttled";
            case "upstream_error" -> "upstream";
            default -> "internal";
        };
    }

    private MediaReadCredentials resolveReadCredentials(com.coltrack.streamservice.model.Broadcast broadcast) {
        if (!mediaCredentialProperties.isScoped()) {
            return new MediaReadCredentials(properties.getMediaReadUsername(), properties.getMediaReadPassword());
        }
        if (mediaCredentialService == null || broadcast.tenantId() == null) {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Live media is temporarily unavailable");
        }
        IssuedMediaCredential credential = mediaCredentialService.resolveActive(
                broadcast.cameraId(), MediaCredentialAction.READ);
        if (!broadcast.cameraId().equals(credential.cameraId())
                || !broadcast.tenantId().equals(credential.tenantId())
                || credential.action() != MediaCredentialAction.READ) {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Live media is temporarily unavailable");
        }
        return new MediaReadCredentials(credential.credentialId().toString(), credential.secret());
    }

    private byte[] fetchAuthorizedMedia(com.coltrack.streamservice.model.Broadcast broadcast, String fileName,
                                        MediaReadCredentials readCredentials) {
        List<String> candidates;
        if ("oidc".equalsIgnoreCase(securityMode)) {
            if (broadcast.tenantId() == null) throw new ResponseStatusException(HttpStatus.NOT_FOUND);
            candidates = MediaPath.readCandidates(broadcast.tenantId(), broadcast.cameraId());
        } else {
            candidates = List.of(MediaPath.legacy(broadcast.cameraId()));
        }

        RestClient client = restClientBuilder.clone()
                .baseUrl(trimSlash(properties.getMediaHlsBaseUrl())).build();
        String selectedPath = candidates.get(0);
        if (candidates.size() == 2 && !"index.m3u8".equals(fileName)) {
            ResponseEntity<byte[]> canonicalMaster = getMedia(client, selectedPath, "index.m3u8", readCredentials);
            if (canonicalMaster.getStatusCode().value() == 404) {
                ResponseEntity<byte[]> legacyMaster = getMedia(client, candidates.get(1), "index.m3u8", readCredentials);
                if (legacyMaster.getStatusCode().value() == 404) return null;
                requireSuccessfulMedia(legacyMaster);
                selectedPath = candidates.get(1);
            } else {
                requireSuccessfulMedia(canonicalMaster);
            }
        }
        ResponseEntity<byte[]> upstream;
        if ("index.m3u8".equals(fileName) && candidates.size() == 2) {
            for (String path : candidates) {
                upstream = getMedia(client, path, fileName, readCredentials);
                if (upstream.getStatusCode().value() == 404) continue;
                requireSuccessfulMedia(upstream);
                return upstream.getBody();
            }
            return null;
        }
        upstream = getMedia(client, selectedPath, fileName, readCredentials);
        if (upstream.getStatusCode().value() == 404) return null;
        requireSuccessfulMedia(upstream);
        return upstream.getBody();
    }

    private ResponseEntity<byte[]> getMedia(RestClient client, String path, String fileName,
                                            MediaReadCredentials readCredentials) {
        return client.get()
                .uri("/" + path + "/" + fileName)
                .headers(headers -> headers.setBasicAuth(readCredentials.username(), readCredentials.password()))
                .exchange((request, response) -> {
                    HttpStatusCode status = response.getStatusCode();
                    if (status.value() == 404) return ResponseEntity.status(HttpStatus.NOT_FOUND).build();
                    if (status.is3xxRedirection()) {
                        telemetry.hlsUpstreamRejected(PlaybackTelemetry.UpstreamRejection.REDIRECT);
                        throw new ResponseStatusException(HttpStatus.BAD_GATEWAY,
                                "HLS upstream redirects are not allowed");
                    }
                    if (!status.is2xxSuccessful()) {
                        telemetry.hlsUpstreamRejected(PlaybackTelemetry.UpstreamRejection.UPSTREAM_STATUS);
                        throw new ResponseStatusException(HttpStatus.BAD_GATEWAY,
                                "HLS upstream returned an invalid status");
                    }
                    byte[] body;
                    try {
                        body = BoundedHlsResponseReader.read(response, hlsProxyProperties.maxBytesFor(fileName));
                    } catch (BoundedHlsResponseReader.ResponseTooLargeException oversized) {
                        telemetry.hlsUpstreamRejected(PlaybackTelemetry.UpstreamRejection.OVERSIZED_RESPONSE);
                        throw new ResponseStatusException(HttpStatus.BAD_GATEWAY,
                                "HLS upstream response exceeds the configured size limit");
                    } catch (java.io.IOException readFailure) {
                        throw new org.springframework.web.client.ResourceAccessException(
                                "HLS upstream response read failed", readFailure);
                    }
                    if (body.length == 0) {
                        telemetry.hlsUpstreamRejected(PlaybackTelemetry.UpstreamRejection.EMPTY_RESPONSE);
                        throw new ResponseStatusException(HttpStatus.BAD_GATEWAY,
                                "HLS upstream returned an empty response");
                    }
                    return ResponseEntity.status(status).body(body);
                });
    }

    private record MediaReadCredentials(String username, String password) {
        @Override public String toString() { return "MediaReadCredentials[username=<redacted>, password=<redacted>]"; }
    }

    private void requireSuccessfulMedia(ResponseEntity<?> response) {
        if (!response.getStatusCode().is2xxSuccessful()) {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE,
                    "Live media is temporarily unavailable");
        }
    }

    private void checkRateLimit(String keyPrefix, HttpServletRequest request) {
        // OIDC playback requests are centrally limited by the Gateway's shared Redis buckets.
        if ("oidc".equalsIgnoreCase(securityMode)) return;
        String remote = request.getRemoteAddr() == null ? "unknown" : request.getRemoteAddr();
        if (!rateLimiter.allow(keyPrefix + remote, properties.getRateLimitPerMinute())) {
            throw new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS);
        }
    }

    private static boolean isTimeout(Throwable error) {
        for (Throwable cause = error; cause != null; cause = cause.getCause()) {
            if (cause instanceof HttpTimeoutException || cause instanceof SocketTimeoutException
                    || cause instanceof java.util.concurrent.TimeoutException) return true;
        }
        return false;
    }

    private boolean elapsedAtResponseDeadline(long startedNanos) {
        long elapsed = System.nanoTime() - startedNanos;
        return elapsed >= (long) (hlsProxyProperties.getResponseTimeout().toNanos() * 0.8);
    }

    static String rewritePlaylist(String playlist, UUID publicId, String token) {
        String[] lines = playlist.split("\\R", -1);
        StringBuilder result = new StringBuilder();
        for (String line : lines) {
            String trimmed = line.trim();
            if (!trimmed.isEmpty() && !trimmed.startsWith("#")) {
                line = playbackPath(publicId, safeReference(trimmed), token);
            } else if (line.startsWith("#") && URI_ATTRIBUTE_MARKER.matcher(line).find()) {
                Matcher matcher = URI_ATTRIBUTE.matcher(line);
                StringBuffer rewritten = new StringBuffer();
                int rewrittenReferences = 0;
                while (matcher.find()) {
                    rewrittenReferences++;
                    matcher.appendReplacement(rewritten, Matcher.quoteReplacement("URI=\"" + playbackPath(publicId, safeReference(matcher.group(1)), token) + "\""));
                }
                Matcher markers = URI_ATTRIBUTE_MARKER.matcher(line);
                int declaredReferences = 0;
                while (markers.find()) declaredReferences++;
                if (rewrittenReferences == 0 || rewrittenReferences != declaredReferences) {
                    throw new ResponseStatusException(HttpStatus.BAD_GATEWAY, "Invalid HLS URI attribute");
                }
                matcher.appendTail(rewritten);
                line = rewritten.toString();
            }
            result.append(line).append('\n');
        }
        return result.toString();
    }

    private static String safeReference(String value) {
        if (value == null || !SAFE_REFERENCE.matcher(value).matches() || value.contains("..")) {
            throw new ResponseStatusException(HttpStatus.BAD_GATEWAY, "Invalid HLS reference");
        }
        return value;
    }

    private static String playbackPath(UUID publicId, String file, String token) {
        return "/broadcast-play/" + publicId + "/" + file + "?token=" + token;
    }

    private static boolean safeFileName(String value) {
        return SAFE_REFERENCE.matcher(value).matches() && !value.contains("..") && !value.equals(".");
    }

    private static String trimSlash(String value) {
        return value.endsWith("/") ? value.substring(0, value.length() - 1) : value;
    }

    private static AuthenticatedPrincipal principal(Jwt jwt) {
        return new AuthenticatedPrincipal(jwt.getIssuer().toString(), jwt.getSubject(),
                jwt.getClaimAsString("email"), Boolean.TRUE.equals(jwt.getClaim("email_verified")),
                jwt.getClaimAsString("name"));
    }

    @ExceptionHandler(BroadcastService.PrivateBroadcastException.class)
    public ResponseEntity<String> privateBroadcast() {
        return ResponseEntity.status(HttpStatus.UNAUTHORIZED).body("Authentication required");
    }

    @ExceptionHandler(BroadcastService.BroadcastOfflineException.class)
    public ResponseEntity<String> offline() {
        return ResponseEntity.status(HttpStatus.GONE).body("Broadcast is unavailable");
    }

    @ExceptionHandler(BroadcastService.BroadcastNotFoundException.class)
    public ResponseEntity<String> notFound() {
        return ResponseEntity.notFound().build();
    }

    @ExceptionHandler(TenantQuotaGuard.QuotaExceededException.class)
    public ResponseEntity<ViewerQuotaError> viewerQuotaExceeded(TenantQuotaGuard.QuotaExceededException error) {
        return ResponseEntity.status(HttpStatus.TOO_MANY_REQUESTS).body(new ViewerQuotaError(
                error.code(), "MAX_CONCURRENT_VIEWERS", error.used(), error.limit()));
    }

    @ExceptionHandler(TenantQuotaGuard.QuotaAuthorityUnavailableException.class)
    public ResponseEntity<ViewerQuotaError> viewerQuotaUnavailable() {
        return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE)
                .body(new ViewerQuotaError("QUOTA_AUTHORITY_UNAVAILABLE", "MAX_CONCURRENT_VIEWERS", null, null));
    }

    @ExceptionHandler(ViewerSessionService.InvalidSessionCredentialException.class)
    public ResponseEntity<String> invalidViewerSession() {
        return ResponseEntity.status(HttpStatus.UNAUTHORIZED).body("Playback session is invalid");
    }

    @ExceptionHandler(ViewerSessionService.SessionCredentialConflictException.class)
    public ResponseEntity<ViewerQuotaError> viewerSessionConflict() {
        return ResponseEntity.status(HttpStatus.CONFLICT)
                .body(new ViewerQuotaError("PLAYBACK_SESSION_INVALID", null, null, null));
    }

    public record SessionRequest(String credential) {}
    public record LegacySession(Instant expiresAt, String token, String playlistUrl) {}
    public record ViewerQuotaError(String code, String resource, Long currentUsage, Integer limit) {}
}
