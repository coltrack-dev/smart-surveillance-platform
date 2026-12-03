package com.coltrack.streamservice.controller;

import com.coltrack.streamservice.config.BroadcastProperties;
import com.coltrack.streamservice.config.HlsProxyProperties;
import com.coltrack.streamservice.config.RestClientConfig;
import com.coltrack.streamservice.model.Broadcast;
import com.coltrack.streamservice.model.BroadcastVisibility;
import com.coltrack.streamservice.security.BroadcastRateLimiter;
import com.coltrack.streamservice.service.BroadcastService;
import com.coltrack.identity.security.TenantAuthorization;
import com.coltrack.identity.quota.TenantQuotaGuard;
import jakarta.servlet.http.HttpServletRequest;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.web.client.RestClient;
import org.springframework.web.server.ResponseStatusException;

import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.net.InetSocketAddress;
import com.sun.net.httpserver.HttpServer;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class BroadcastPlaybackControllerTest {
    @Test
    void viewerQuotaErrorIncludesStableCodeMetricUsageAndLimit() {
        BroadcastPlaybackController controller = new BroadcastPlaybackController(
                mock(BroadcastService.class), new BroadcastProperties(), new BroadcastRateLimiter(),
                mock(RestClient.Builder.class),
                new TenantAuthorization((principal, tenant) -> java.util.Optional.empty(),
                        (principal, tenant, permission) -> false));

        var response = controller.viewerQuotaExceeded(
                new TenantQuotaGuard.QuotaExceededException(TenantQuotaGuard.Resource.VIEWER, 4, 4));

        assertEquals(HttpStatus.TOO_MANY_REQUESTS, response.getStatusCode());
        assertEquals(new BroadcastPlaybackController.ViewerQuotaError(
                "VIEWER_QUOTA_EXCEEDED", "MAX_CONCURRENT_VIEWERS", 4L, 4), response.getBody());
    }

    @Test
    void rewritesPlaylistSegmentsAndEncryptionKeyToProtectedUrls() {
        UUID id = UUID.randomUUID();
        String playlist = "#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI=\"key.bin\"\n#EXTINF:2,\nsegment01.ts\n";

        String result = BroadcastPlaybackController.rewritePlaylist(playlist, id, "signed-token");

        assertTrue(result.contains("URI=\"/broadcast-play/" + id + "/key.bin?token=signed-token\""));
        assertTrue(result.contains("/broadcast-play/" + id + "/segment01.ts?token=signed-token"));
    }

    @Test
    void rejectsExternalPlaylistReferences() {
        assertThrows(ResponseStatusException.class, () ->
                BroadcastPlaybackController.rewritePlaylist("#EXTM3U\nhttps://outside.example/segment.ts\n", UUID.randomUUID(), "token"));
    }

    @Test
    void rejectsUnrecognizedKeyUriSyntaxInsteadOfLeavingItUnprotected() {
        assertThrows(ResponseStatusException.class, () ->
                BroadcastPlaybackController.rewritePlaylist("#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI=key.bin\n", UUID.randomUUID(), "token"));
    }

    @Test
    void capsConcurrentUpstreamRequestsAt32AndReleasesSlotsAfterCompletion() throws Exception {
        UUID publicId = UUID.randomUUID();
        Broadcast broadcast = new Broadcast(UUID.randomUUID(), UUID.randomUUID(), publicId,
                BroadcastVisibility.PUBLIC, true, 1, Instant.now(), Instant.now());
        BroadcastService service = mock(BroadcastService.class);
        when(service.authorizePlayback(eq(publicId), eq("signed"), any())).thenReturn(broadcast);

        CountDownLatch enteredUpstream = new CountDownLatch(32);
        CountDownLatch releaseUpstream = new CountDownLatch(1);
        HttpServer upstream = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        ExecutorService upstreamWorkers = Executors.newCachedThreadPool();
        upstream.setExecutor(upstreamWorkers);
        upstream.createContext("/", exchange -> {
            enteredUpstream.countDown();
            try {
                if (!releaseUpstream.await(10, TimeUnit.SECONDS)) return;
                byte[] body = new byte[]{1, 2, 3};
                exchange.sendResponseHeaders(200, body.length);
                exchange.getResponseBody().write(body);
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
            } finally {
                exchange.close();
            }
        });
        upstream.start();
        BroadcastProperties properties = new BroadcastProperties();
        properties.setMediaHlsBaseUrl("http://127.0.0.1:" + upstream.getAddress().getPort());
        properties.setMediaReadUsername("reader");
        properties.setMediaReadPassword("read-secret");
        HlsProxyProperties hls = new HlsProxyProperties();
        RestClient.Builder builder = new RestClientConfig().broadcastPlaybackRestClientBuilder(hls);

        BroadcastPlaybackController controller = new BroadcastPlaybackController(
                service, properties, new BroadcastRateLimiter(), builder,
                new TenantAuthorization((principal, tenant) -> java.util.Optional.empty(), (principal, tenant, permission) -> false));
        ExecutorService workers = Executors.newFixedThreadPool(32);
        try {
            List<Future<Integer>> requests = new ArrayList<>();
            for (int i = 0; i < 32; i++) {
                requests.add(workers.submit(() -> status(controller, publicId)));
            }
            assertTrue(enteredUpstream.await(5, TimeUnit.SECONDS), "all 32 slots must be occupied upstream");

            ResponseStatusException overflow = assertThrows(ResponseStatusException.class,
                    () -> controller.file(publicId, "segment.ts", "signed", request()));
            assertEquals(HttpStatus.TOO_MANY_REQUESTS, overflow.getStatusCode());

            releaseUpstream.countDown();
            for (Future<Integer> request : requests) assertEquals(200, request.get(5, TimeUnit.SECONDS));
            assertEquals(200, status(controller, publicId), "a released slot must admit the next request");
        } finally {
            releaseUpstream.countDown();
            workers.shutdownNow();
            upstream.stop(0);
            upstreamWorkers.shutdownNow();
        }
    }

    private static int status(BroadcastPlaybackController controller, UUID publicId) throws Exception {
        return controller.file(publicId, "segment.ts", "signed", request()).getStatusCode().value();
    }

    private static HttpServletRequest request() {
        MockHttpServletRequest request = new MockHttpServletRequest();
        request.setRemoteAddr("127.0.0.1");
        return request;
    }
}
