package com.coltrack.gateway.security;

import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.springframework.cloud.gateway.filter.GatewayFilterChain;
import org.springframework.mock.http.server.reactive.MockServerHttpRequest;
import org.springframework.mock.web.server.MockServerWebExchange;
import reactor.core.publisher.Mono;

import static org.junit.jupiter.api.Assertions.*;

class StreamingEdgeAccessLogFilterTest {
    @Test
    void accessRecordOmitsPlaybackQueryAndStripsUntrustedForwardedHeaders() {
        Logger logger = (Logger) LoggerFactory.getLogger(StreamingEdgeAccessLogFilter.class);
        ListAppender<ILoggingEvent> appender = new ListAppender<>();
        appender.start();
        logger.addAppender(appender);
        String grant = "sensitive-playback-grant";
        var exchange = MockServerWebExchange.from(MockServerHttpRequest
                .get("/broadcast-play/11111111-1111-1111-1111-111111111111/index.m3u8?token=" + grant)
                .header("Forwarded", "for=203.0.113.99;proto=https")
                .header("X-Forwarded-For", "203.0.113.99")
                .header("X-Forwarded-Proto", "https")
                .build());
        GatewayFilterChain chain = routed -> {
            assertNull(routed.getRequest().getHeaders().getFirst("Forwarded"));
            assertNull(routed.getRequest().getHeaders().getFirst("X-Forwarded-For"));
            assertNull(routed.getRequest().getHeaders().getFirst("X-Forwarded-Proto"));
            routed.getResponse().setStatusCode(org.springframework.http.HttpStatus.OK);
            return Mono.empty();
        };

        try {
            var edge = new StreamingEdgeProperties();
            edge.setIdentitySecret(java.util.Base64.getEncoder().encodeToString(new byte[32]));
            var resolver = new PlaybackClientIdentityResolver(edge);
            new StreamingEdgeAccessLogFilter(resolver).filter(exchange, chain).block();
            String records = appender.list.stream().map(ILoggingEvent::getFormattedMessage)
                    .reduce("", (left, right) -> left + "\n" + right);
            assertTrue(records.contains("path=/broadcast-play/11111111-1111-1111-1111-111111111111/index.m3u8"));
            assertTrue(records.contains("status=200"));
            assertFalse(records.contains(grant));
            assertFalse(records.contains("203.0.113.99"));
        } finally {
            logger.detachAppender(appender);
            appender.stop();
        }
    }
}
