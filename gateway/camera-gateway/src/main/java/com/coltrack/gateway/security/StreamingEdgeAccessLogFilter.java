package com.coltrack.gateway.security;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.cloud.gateway.filter.GatewayFilterChain;
import org.springframework.cloud.gateway.filter.GlobalFilter;
import org.springframework.core.Ordered;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

import java.util.List;

/** Emits query-free edge access records and strips caller-controlled proxy metadata. */
@Component
@ConditionalOnProperty(name = "app.security.mode", havingValue = "oidc")
public class StreamingEdgeAccessLogFilter implements GlobalFilter, Ordered {
    private static final Logger log = LoggerFactory.getLogger(StreamingEdgeAccessLogFilter.class);
    private static final List<String> FORWARDED_HEADERS = List.of(
            "Forwarded", "X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Port",
            "X-Forwarded-Proto", "X-Forwarded-Prefix");
    private final PlaybackClientIdentityResolver identities;

    public StreamingEdgeAccessLogFilter(PlaybackClientIdentityResolver identities) {
        this.identities = identities;
    }

    @Override
    public int getOrder() {
        return Ordered.HIGHEST_PRECEDENCE;
    }

    @Override
    public Mono<Void> filter(ServerWebExchange exchange, GatewayFilterChain chain) {
        ServerHttpRequest request = exchange.getRequest();
        String path = request.getPath().value(); // Path excludes the query string.
        if (isPlaybackPath(path)) {
            identities.resolve(request).ifPresent(key ->
                    exchange.getAttributes().put(PlaybackClientIdentityResolver.CLIENT_KEY_ATTRIBUTE, key));
        }
        ServerHttpRequest sanitized = request.mutate()
                .headers(headers -> FORWARDED_HEADERS.forEach(headers::remove))
                .build();
        ServerWebExchange routed = exchange.mutate().request(sanitized).build();
        long started = System.nanoTime();

        return chain.filter(routed).doFinally(signal -> {
            int status = routed.getResponse().getStatusCode() == null
                    ? 0 : routed.getResponse().getStatusCode().value();
            long elapsedMillis = (System.nanoTime() - started) / 1_000_000;
            log.info("streaming_access method={} path={} status={} duration_ms={}",
                    request.getMethod(), path, status, elapsedMillis);
        });
    }

    private static boolean isPlaybackPath(String path) {
        return path.startsWith("/broadcast-play/") || path.startsWith("/api/playback/")
                || path.matches("/api/v1/broadcasts/[^/]+/playback");
    }
}
