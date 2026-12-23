package com.coltrack.agentmanager.service;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.time.Instant;
import java.util.HexFormat;

@Service
public class EnrollmentRateLimiter {
    private static final Duration WINDOW = Duration.ofMinutes(1);
    private final JdbcTemplate jdbc;

    public EnrollmentRateLimiter(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    public void consume(String scope, String subject, int limit) {
        if (subject == null || subject.isBlank()) throw new RateLimitExceededException();
        Instant now = Instant.now();
        Instant resetBefore = now.minus(WINDOW);
        Integer count = jdbc.queryForObject("""
                INSERT INTO agent_manager.request_rate_limits (subject_hash, window_started_at, request_count, updated_at)
                VALUES (?, ?, 1, ?)
                ON CONFLICT (subject_hash) DO UPDATE SET
                    window_started_at = CASE WHEN agent_manager.request_rate_limits.window_started_at <= ?
                        THEN EXCLUDED.window_started_at ELSE agent_manager.request_rate_limits.window_started_at END,
                    request_count = CASE WHEN agent_manager.request_rate_limits.window_started_at <= ?
                        THEN 1 ELSE agent_manager.request_rate_limits.request_count + 1 END,
                    updated_at = EXCLUDED.updated_at
                RETURNING request_count
                """, Integer.class, hash(scope + "\n" + subject), java.sql.Timestamp.from(now), java.sql.Timestamp.from(now),
                java.sql.Timestamp.from(resetBefore), java.sql.Timestamp.from(resetBefore));
        if (count == null || count > limit) throw new RateLimitExceededException();
    }

    private static String hash(String value) {
        try { return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8))); }
        catch (Exception impossible) { throw new IllegalStateException(impossible); }
    }

    public static class RateLimitExceededException extends RuntimeException {}
}
