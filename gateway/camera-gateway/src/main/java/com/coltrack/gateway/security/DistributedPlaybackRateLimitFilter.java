package com.coltrack.gateway.security;

import io.micrometer.core.instrument.MeterRegistry;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.cloud.gateway.filter.GatewayFilterChain;
import org.springframework.cloud.gateway.filter.GlobalFilter;
import org.springframework.core.Ordered;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;

/** Shared, atomic token buckets for public playback requests. Redis failure denies access. */
@Component
@ConditionalOnProperty(name = "app.security.mode", havingValue = "oidc")
public class DistributedPlaybackRateLimitFilter implements GlobalFilter, Ordered {
    private static final Logger log = LoggerFactory.getLogger(DistributedPlaybackRateLimitFilter.class);
    private static final String LUA = """
            local now = redis.call('TIME')
            now = now[1] * 1000 + math.floor(now[2] / 1000)
            local state = redis.call('HMGET', KEYS[1], 'tokens', 'last')
            local burst = tonumber(ARGV[1])
            local rate = tonumber(ARGV[2])
            local ttl = tonumber(ARGV[3])
            local tokens = burst
            local last = now
            if state[1] then tokens = tonumber(state[1]) end
            if state[2] then last = tonumber(state[2]) end
            local elapsed = math.max(0, now - last)
            tokens = math.min(burst, tokens + elapsed * rate / 1000)
            local allowed = 0
            if tokens >= 1 then
              tokens = tokens - 1
              allowed = 1
            end
            redis.call('HSET', KEYS[1], 'tokens', tokens, 'last', now)
            redis.call('PEXPIRE', KEYS[1], ttl)
            return allowed
            """;
    private static final RedisScript<Long> TOKEN_BUCKET = new DefaultRedisScript<>(LUA, Long.class);
    private static final Duration REDIS_DECISION_TIMEOUT = Duration.ofSeconds(2);

    private final ReactiveStringRedisTemplate redis;
    private final MeterRegistry meters;
    private final PlaybackRateLimitProperties properties;

    public DistributedPlaybackRateLimitFilter(ReactiveStringRedisTemplate redis, MeterRegistry meters,
                                               PlaybackRateLimitProperties properties) {
        this.redis = redis;
        this.meters = meters;
        this.properties = properties;
        validate(properties.getSessionAdmission());
        validate(properties.getGrantIssuanceRenewal());
        validate(properties.getMetadata());
        validate(properties.getHls());
        validate(properties.getSessionRelease());
    }

    @Override
    public int getOrder() { return Ordered.HIGHEST_PRECEDENCE + 1; }

    @Override
    public Mono<Void> filter(ServerWebExchange exchange, GatewayFilterChain chain) {
        List<NamedPolicy> policies = policies(exchange);
        if (policies.isEmpty()) return chain.filter(exchange);

        String clientKey = exchange.getAttribute(PlaybackClientIdentityResolver.CLIENT_KEY_ATTRIBUTE);
        if (clientKey == null) return denyDependency(exchange, policies.getFirst().name());
        return apply(exchange, chain, policies, 0, clientKey);
    }

    private Mono<Void> apply(ServerWebExchange exchange, GatewayFilterChain chain,
                             List<NamedPolicy> policies, int index, String clientKey) {
        if (index >= policies.size()) return chain.filter(exchange);
        NamedPolicy named = policies.get(index);
        PlaybackRateLimitProperties.Policy policy = named.policy();
        String key = "streaming:playback:rate:v1:" + named.name() + ":" + clientKey;
        List<String> args = List.of(Integer.toString(policy.getBurstCapacity()),
                Double.toString(policy.getReplenishPerSecond()), Long.toString(policy.ttlMillis()));

        return redis.execute(TOKEN_BUCKET, List.of(key), args.toArray())
                .single()
                .timeout(REDIS_DECISION_TIMEOUT)
                .onErrorResume(error -> Mono.just(-1L))
                .flatMap(allowed -> {
                    if (allowed < 0) return denyDependency(exchange, named.name());
                    decision(named.name(), allowed == 1 ? "allowed" : "rejected");
                    if (allowed != 1) return reject(exchange, named.name());
                    return apply(exchange, chain, policies, index + 1, clientKey);
                });
    }

    private Mono<Void> reject(ServerWebExchange exchange, String policy) {
        log.warn("playback_audit action=rate_limit_rejected policy={}", policy);
        exchange.getResponse().setStatusCode(HttpStatus.TOO_MANY_REQUESTS);
        exchange.getResponse().getHeaders().set("Retry-After", "1");
        return exchange.getResponse().setComplete();
    }

    private Mono<Void> denyDependency(ServerWebExchange exchange, String policy) {
        decision(policy, "unavailable");
        log.error("playback_audit action=rate_limit_unavailable policy={}", policy);
        if (exchange.getResponse().isCommitted()) return Mono.empty();
        exchange.getResponse().setStatusCode(HttpStatus.SERVICE_UNAVAILABLE);
        exchange.getResponse().getHeaders().set("Retry-After", "5");
        return exchange.getResponse().setComplete();
    }

    private void decision(String policy, String outcome) {
        meters.counter("playback_rate_limit_requests", "policy", policy, "outcome", outcome).increment();
    }

    private static void validate(PlaybackRateLimitProperties.Policy policy) {
        if (policy.getBurstCapacity() < 1 || !Double.isFinite(policy.getReplenishPerSecond())
                || policy.getReplenishPerSecond() <= 0) {
            throw new IllegalArgumentException("Playback rate-limit policies require positive finite rates and burst capacity");
        }
    }

    private List<NamedPolicy> policies(ServerWebExchange exchange) {
        String path = exchange.getRequest().getPath().value();
        String method = exchange.getRequest().getMethod() == null ? "" : exchange.getRequest().getMethod().name();
        List<NamedPolicy> result = new ArrayList<>(2);
        if ("POST".equals(method) && isPlaybackSuffix(path, "session")) {
            result.add(new NamedPolicy("session_admission", properties.getSessionAdmission()));
            result.add(new NamedPolicy("grant_issuance_renewal", properties.getGrantIssuanceRenewal()));
        } else if ("DELETE".equals(method) && isPlaybackSuffix(path, "session")) {
            result.add(new NamedPolicy("session_release", properties.getSessionRelease()));
        } else if ("GET".equals(method) && isPlaybackSuffix(path, "token")) {
            result.add(new NamedPolicy("grant_issuance_renewal", properties.getGrantIssuanceRenewal()));
        } else if ("GET".equals(method) && path.matches("/api/v1/broadcasts/[^/]+/playback")) {
            result.add(new NamedPolicy("broadcast_metadata", properties.getMetadata()));
        } else if ("GET".equals(method) && path.matches("/broadcast-play/[^/]+/[^/]+")) {
            result.add(new NamedPolicy("hls", properties.getHls()));
        }
        return result;
    }

    private static boolean isPlaybackSuffix(String path, String suffix) {
        return path.matches("/api/playback/[^/]+/" + suffix);
    }

    private record NamedPolicy(String name, PlaybackRateLimitProperties.Policy policy) {}
}
