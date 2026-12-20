package com.coltrack.streamservice.controller;

import com.coltrack.identity.security.TenantAuthorization;
import com.coltrack.streamservice.config.BroadcastProperties;
import com.coltrack.streamservice.config.HlsProxyProperties;
import com.coltrack.streamservice.media.MediaCredentialProperties;
import com.coltrack.streamservice.config.RestClientConfig;
import com.coltrack.streamservice.metrics.PlaybackDeliveryTracker;
import com.coltrack.streamservice.metrics.PlaybackTelemetry;
import com.coltrack.streamservice.model.Broadcast;
import com.coltrack.streamservice.model.BroadcastVisibility;
import com.coltrack.streamservice.security.BroadcastRateLimiter;
import com.coltrack.streamservice.service.BroadcastService;
import com.sun.net.httpserver.HttpServer;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import jakarta.servlet.http.HttpServletRequest;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;

import java.net.InetSocketAddress;
import java.time.Instant;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class BroadcastPlaybackDeliveryTelemetryTest {
    @Test
    void playlistPollingDoesNotActivateDeliveryAndSuccessfulSegmentRetriesCountApplicationBytes() throws Exception {
        UUID publicId = UUID.randomUUID();
        UUID tenantId = UUID.randomUUID();
        UUID cameraId = UUID.randomUUID();
        UUID sessionId = UUID.randomUUID();
        Broadcast broadcast = new Broadcast(UUID.randomUUID(), cameraId, publicId,
                BroadcastVisibility.PUBLIC, true, 1, Instant.now(), Instant.now(), tenantId);
        BroadcastService service = mock(BroadcastService.class);
        when(service.authorizePlaybackRequest(eq(publicId), eq("signed"), any()))
                .thenReturn(new BroadcastService.PlaybackAuthorization(broadcast, sessionId));
        PlaybackDeliveryTracker tracker = mock(PlaybackDeliveryTracker.class);
        doThrow(new IllegalStateException("synthetic telemetry failure"))
                .when(tracker).segmentServed(any(), any(), any());
        HttpServer upstream = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        upstream.createContext("/", exchange -> {
            byte[] body = exchange.getRequestURI().getPath().endsWith(".m3u8")
                    ? "#EXTM3U\nsegment.ts\n".getBytes(java.nio.charset.StandardCharsets.UTF_8)
                    : new byte[]{1, 2, 3};
            exchange.sendResponseHeaders(200, body.length);
            exchange.getResponseBody().write(body);
            exchange.close();
        });
        upstream.start();

        BroadcastProperties properties = new BroadcastProperties();
        properties.setMediaHlsBaseUrl("http://127.0.0.1:" + upstream.getAddress().getPort());
        properties.setMediaReadUsername("reader");
        properties.setMediaReadPassword("synthetic-read-secret");
        HlsProxyProperties hls = new HlsProxyProperties();
        var registry = new SimpleMeterRegistry();
            PlaybackTelemetry telemetry = new PlaybackTelemetry(registry);
            var builder = new RestClientConfig().broadcastPlaybackRestClientBuilder(hls);
            var controller = new BroadcastPlaybackController(service, properties, new BroadcastRateLimiter(),
                    builder, new TenantAuthorization((principal, tenant) -> java.util.Optional.empty(),
                    (principal, tenant, permission) -> false), new MediaCredentialProperties(), null,
                    hls, telemetry, tracker);

            try {
                MockHttpServletRequest spoofed = (MockHttpServletRequest) request();
                spoofed.addHeader(BroadcastPlaybackController.DELIVERY_TENANT_HEADER, UUID.randomUUID().toString());
                spoofed.addHeader(BroadcastPlaybackController.DELIVERY_CAMERA_HEADER, UUID.randomUUID().toString());
                var playlist = controller.file(publicId, "index.m3u8", "signed", spoofed);
                assertEquals(200, playlist.getStatusCode().value());
                assertEquals(tenantId.toString(), playlist.getHeaders().getFirst(BroadcastPlaybackController.DELIVERY_TENANT_HEADER));
                assertEquals(cameraId.toString(), playlist.getHeaders().getFirst(BroadcastPlaybackController.DELIVERY_CAMERA_HEADER));
                verifyNoInteractions(tracker);

                for (int attempt = 0; attempt < 2; attempt++) {
                    assertEquals(200, controller.file(publicId, "segment.ts", "signed", request())
                            .getStatusCode().value());
                }

                verify(tracker, times(2)).segmentServed(sessionId, tenantId, cameraId);
                assertEquals(6.0, registry.get("streaming_playback_application_served_bytes")
                        .tag("tenant_id", tenantId.toString()).tag("camera_id", cameraId.toString())
                        .tag("media_kind", "segment").counter().count());
                assertEquals(2.0, registry.get("streaming_playback_delivery_requests")
                        .tag("tenant_id", tenantId.toString()).tag("camera_id", cameraId.toString())
                        .tag("media_kind", "segment").tag("outcome", "success").counter().count());
                assertEquals(2.0, registry.get("streaming_playback_telemetry_failures").counter().count());
            } finally {
                upstream.stop(0);
            }
    }

    @Test
    void invalidGrantErrorsAreGlobalAndCannotBeAttributedToAnUntrustedCamera() {
        UUID publicId = UUID.randomUUID();
        BroadcastService service = mock(BroadcastService.class);
        when(service.authorizePlaybackRequest(eq(publicId), eq("expired"), any()))
                .thenThrow(new BroadcastService.PrivateBroadcastException());
        var registry = new SimpleMeterRegistry();
            var telemetry = new PlaybackTelemetry(registry);
            var controller = new BroadcastPlaybackController(service, new BroadcastProperties(),
                    new BroadcastRateLimiter(), mock(org.springframework.web.client.RestClient.Builder.class),
                    new TenantAuthorization((principal, tenant) -> java.util.Optional.empty(),
                            (principal, tenant, permission) -> false), new MediaCredentialProperties(), null,
                    new HlsProxyProperties(), telemetry, mock(PlaybackDeliveryTracker.class));

            assertThrows(BroadcastService.PrivateBroadcastException.class,
                    () -> controller.file(publicId, "segment.ts", "expired", request()));
            assertEquals(1.0, registry.get("streaming_playback_delivery_requests")
                    .tag("tenant_id", "unattributed").tag("camera_id", "unattributed")
                    .tag("media_kind", "segment").tag("outcome", "denied").counter().count());
            assertTrue(registry.find("streaming_playback_delivery_errors")
                    .tag("tenant_id", "untrusted").counter() == null);
    }

    @Test
    void authorizedLegacyPlaybackWithoutTenantAttributionSucceedsWithoutTrustedHeaders() throws Exception {
        UUID publicId = UUID.randomUUID();
        UUID cameraId = UUID.randomUUID();
        Broadcast broadcast = new Broadcast(UUID.randomUUID(), cameraId, publicId,
                BroadcastVisibility.PUBLIC, true, 1, Instant.now(), Instant.now());
        BroadcastService service = mock(BroadcastService.class);
        when(service.authorizePlaybackRequest(eq(publicId), eq("signed"), any()))
                .thenReturn(new BroadcastService.PlaybackAuthorization(broadcast, null));
        HttpServer upstream = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        upstream.createContext("/", exchange -> {
            byte[] body = "#EXTM3U\n".getBytes(java.nio.charset.StandardCharsets.UTF_8);
            exchange.sendResponseHeaders(200, body.length);
            exchange.getResponseBody().write(body);
            exchange.close();
        });
        upstream.start();

        BroadcastProperties properties = new BroadcastProperties();
        properties.setMediaHlsBaseUrl("http://127.0.0.1:" + upstream.getAddress().getPort());
        properties.setMediaReadUsername("reader");
        properties.setMediaReadPassword("synthetic-read-secret");
        HlsProxyProperties hls = new HlsProxyProperties();
        PlaybackTelemetry telemetry = new PlaybackTelemetry(new SimpleMeterRegistry());
        var controller = new BroadcastPlaybackController(service, properties, new BroadcastRateLimiter(),
                new RestClientConfig().broadcastPlaybackRestClientBuilder(hls),
                new TenantAuthorization((principal, tenant) -> java.util.Optional.empty(),
                        (principal, tenant, permission) -> false), new MediaCredentialProperties(), null,
                hls, telemetry, mock(PlaybackDeliveryTracker.class));

        try {
            MockHttpServletRequest spoofed = (MockHttpServletRequest) request();
            spoofed.addHeader(BroadcastPlaybackController.DELIVERY_TENANT_HEADER, UUID.randomUUID().toString());
            spoofed.addHeader(BroadcastPlaybackController.DELIVERY_CAMERA_HEADER, UUID.randomUUID().toString());
            var response = controller.file(publicId, "index.m3u8", "signed", spoofed);
            assertEquals(200, response.getStatusCode().value());
            assertNull(response.getHeaders().getFirst(BroadcastPlaybackController.DELIVERY_TENANT_HEADER));
            assertNull(response.getHeaders().getFirst(BroadcastPlaybackController.DELIVERY_CAMERA_HEADER));
        } finally {
            upstream.stop(0);
        }
    }

    private static HttpServletRequest request() {
        MockHttpServletRequest request = new MockHttpServletRequest();
        request.setRemoteAddr("127.0.0.1");
        return request;
    }
}
