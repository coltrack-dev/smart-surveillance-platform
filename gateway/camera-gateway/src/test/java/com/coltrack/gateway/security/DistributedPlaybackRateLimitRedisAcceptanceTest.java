package com.coltrack.gateway.security;

import org.junit.jupiter.api.Test;
import org.springframework.data.redis.connection.RedisStandaloneConfiguration;
import org.springframework.data.redis.connection.RedisPassword;
import org.springframework.data.redis.connection.lettuce.LettuceConnectionFactory;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import org.springframework.cloud.gateway.filter.GatewayFilterChain;
import org.springframework.http.HttpStatus;
import org.springframework.mock.http.server.reactive.MockServerHttpRequest;
import org.springframework.mock.web.server.MockServerWebExchange;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;

/** Opt-in runtime acceptance; requires an isolated Redis endpoint supplied by the caller. */
class DistributedPlaybackRateLimitRedisAcceptanceTest {
    @Test
    void twoIndependentGatewayLimitersShareAtomicBucketsAndRecoverOnRefill() throws Exception {
        String host = System.getenv("PHASE35B_REDIS_HOST");
        String password = System.getenv("PHASE35B_REDIS_PASSWORD");
        if (host == null || password == null) {
            org.junit.jupiter.api.Assumptions.abort("Set PHASE35B_REDIS_HOST/PASSWORD for isolated Redis acceptance");
        }
        var firstFactory = factory(host, password);
        var secondFactory = factory(host, password);
        var firstRedis = new ReactiveStringRedisTemplate(firstFactory);
        var secondRedis = new ReactiveStringRedisTemplate(secondFactory);
        var properties = new PlaybackRateLimitProperties();
        properties.getHls().setBurstCapacity(4);
        properties.getHls().setReplenishPerSecond(5.0);
        var meters = new SimpleMeterRegistry();
        var first = new DistributedPlaybackRateLimitFilter(firstRedis, meters, properties);
        var second = new DistributedPlaybackRateLimitFilter(secondRedis, meters, properties);
        String client = UUID.randomUUID().toString().replace("-", "");
        GatewayFilterChain accepted = exchange -> {
            exchange.getResponse().setStatusCode(HttpStatus.OK);
            return Mono.empty();
        };
        try {
            var outcomes = Flux.range(0, 32)
                    .flatMap(index -> {
                        var exchange = exchange(client);
                        return (index % 2 == 0 ? first : second).filter(exchange, accepted)
                                .then(Mono.fromSupplier(() -> exchange.getResponse().getStatusCode().value()));
                    }, 32)
                    .collectList().block(Duration.ofSeconds(15));
            assertNotNull(outcomes);
            assertEquals(4, outcomes.stream().filter(status -> status == 200).count());
            assertEquals(28, outcomes.stream().filter(status -> status == 429).count());
            assertEquals(4, meters.get("playback_rate_limit_requests").tag("policy", "hls")
                    .tag("outcome", "allowed").counter().count());
            assertEquals(28, meters.get("playback_rate_limit_requests").tag("policy", "hls")
                    .tag("outcome", "rejected").counter().count());
            Duration keyTtl = firstRedis.getExpire("streaming:playback:rate:v1:hls:" + client)
                    .block();
            assertNotNull(keyTtl);
            assertTrue(!keyTtl.isNegative() && !keyTtl.isZero() && keyTtl.compareTo(Duration.ofHours(1)) <= 0);

            Thread.sleep(300);
            var recovered = exchange(client);
            first.filter(recovered, accepted).block(Duration.ofSeconds(5));
            assertEquals(200, recovered.getResponse().getStatusCode().value());
            assertEquals(5, meters.get("playback_rate_limit_requests").tag("policy", "hls")
                    .tag("outcome", "allowed").counter().count());

            var admission = MockServerWebExchange.from(MockServerHttpRequest.post(
                    "/api/playback/11111111-1111-1111-1111-111111111111/session").build());
            admission.getAttributes().put(PlaybackClientIdentityResolver.CLIENT_KEY_ATTRIBUTE,
                    UUID.randomUUID().toString().replace("-", ""));
            first.filter(admission, accepted).block(Duration.ofSeconds(5));
            assertEquals(200, admission.getResponse().getStatusCode().value());
            assertEquals(1, meters.get("playback_rate_limit_requests").tag("policy", "session_admission")
                    .tag("outcome", "allowed").counter().count());
            assertEquals(1, meters.get("playback_rate_limit_requests").tag("policy", "grant_issuance_renewal")
                    .tag("outcome", "allowed").counter().count());
        } finally {
            firstFactory.destroy();
            secondFactory.destroy();
            meters.close();
        }
    }

    @Test
    void returnsServiceUnavailableWhenRedisIsUnreachable() {
        var factory = factory("127.0.0.1", "unimportant", 16380);
        var properties = new PlaybackRateLimitProperties();
        var filter = new DistributedPlaybackRateLimitFilter(new ReactiveStringRedisTemplate(factory),
                new SimpleMeterRegistry(), properties);
        var exchange = exchange(UUID.randomUUID().toString().replace("-", ""));
        try {
            long started = System.nanoTime();
            filter.filter(exchange, ignored -> Mono.empty()).block(Duration.ofSeconds(8));
            long elapsedMillis = Duration.ofNanos(System.nanoTime() - started).toMillis();
            assertEquals(HttpStatus.SERVICE_UNAVAILABLE, exchange.getResponse().getStatusCode());
            assertTrue(elapsedMillis < 4_000, "Redis outage decision must be bounded, took " + elapsedMillis + " ms");
        } finally {
            factory.destroy();
        }
    }

    private static MockServerWebExchange exchange(String client) {
        var exchange = MockServerWebExchange.from(MockServerHttpRequest.get(
                "/broadcast-play/11111111-1111-1111-1111-111111111111/segment.ts").build());
        exchange.getAttributes().put(PlaybackClientIdentityResolver.CLIENT_KEY_ATTRIBUTE, client);
        return exchange;
    }

    private static LettuceConnectionFactory factory(String host, String password) {
        return factory(host, password, 16379);
    }

    private static LettuceConnectionFactory factory(String host, String password, int port) {
        RedisStandaloneConfiguration config = new RedisStandaloneConfiguration(host, port);
        config.setPassword(RedisPassword.of(password));
        LettuceConnectionFactory factory = new LettuceConnectionFactory(config);
        factory.afterPropertiesSet();
        factory.start();
        return factory;
    }
}
