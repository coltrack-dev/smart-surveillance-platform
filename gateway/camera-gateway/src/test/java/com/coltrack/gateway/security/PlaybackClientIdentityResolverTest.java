package com.coltrack.gateway.security;

import org.junit.jupiter.api.Test;
import org.springframework.mock.http.server.reactive.MockServerHttpRequest;

import java.net.InetSocketAddress;
import java.util.Base64;

import static org.junit.jupiter.api.Assertions.*;

class PlaybackClientIdentityResolverTest {
    private static StreamingEdgeProperties properties(String trustedCidrs) {
        StreamingEdgeProperties properties = new StreamingEdgeProperties();
        properties.setIdentitySecret(Base64.getEncoder().encodeToString(new byte[32]));
        properties.setTrustedProxyCidrs(trustedCidrs);
        return properties;
    }

    @Test
    void ignoresForwardedHeadersFromUntrustedPeer() {
        var resolver = new PlaybackClientIdentityResolver(properties("10.0.0.0/8"));
        var first = MockServerHttpRequest.get("/").remoteAddress(new InetSocketAddress("198.51.100.8", 4000))
                .header("X-Forwarded-For", "203.0.113.1").build();
        var second = MockServerHttpRequest.get("/").remoteAddress(new InetSocketAddress("198.51.100.8", 4001))
                .header("X-Forwarded-For", "192.0.2.1").build();
        var distinctPeer = MockServerHttpRequest.get("/").remoteAddress(new InetSocketAddress("198.51.100.9", 4000))
                .header("X-Forwarded-For", "203.0.113.1").build();

        assertEquals(resolver.resolve(first), resolver.resolve(second));
        assertNotEquals(resolver.resolve(first), resolver.resolve(distinctPeer));
        assertFalse(resolver.resolve(first).orElseThrow().contains("198.51.100.8"));
    }

    @Test
    void resolvesClientRightToLeftThroughConfiguredTrustedProxyChain() {
        var resolver = new PlaybackClientIdentityResolver(properties("10.0.0.0/8,192.168.0.0/16"));
        var request = MockServerHttpRequest.get("/").remoteAddress(new InetSocketAddress("10.0.0.4", 443))
                .header("X-Forwarded-For", "203.0.113.17, 192.168.2.8").build();
        var direct = MockServerHttpRequest.get("/").remoteAddress(new InetSocketAddress("203.0.113.17", 9000)).build();

        assertEquals(resolver.resolve(direct), resolver.resolve(request));
    }

    @Test
    void refusesToCollapseTrustedProxyRequestsWhenClientChainIsMissingOrMalformed() {
        var resolver = new PlaybackClientIdentityResolver(properties("10.0.0.0/8"));
        var missing = MockServerHttpRequest.get("/").remoteAddress(new InetSocketAddress("10.0.0.4", 443)).build();
        var malformed = MockServerHttpRequest.get("/").remoteAddress(new InetSocketAddress("10.0.0.4", 443))
                .header("X-Forwarded-For", "unknown").build();

        assertTrue(resolver.resolve(missing).isEmpty());
        assertTrue(resolver.resolve(malformed).isEmpty());
    }
}
