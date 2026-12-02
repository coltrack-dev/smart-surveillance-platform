package com.coltrack.cameraservice.service;

import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import com.coltrack.cameraservice.entity.CameraStatus;
import com.coltrack.cameraservice.repository.CameraRepository;
import org.springframework.data.jpa.repository.Query;

import java.sql.Connection;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** Opt-in PostgreSQL acceptance for the atomic lastStatusChangedAt guard. */
class CameraStatusOrderingPostgresAcceptanceTest {
    private static final String TABLE = "phase34f1_status_ordering_acceptance";
    private static final String UPDATE = "UPDATE " + TABLE + " SET status = ?, changed_at = ? WHERE camera_id = ? "
            + "AND (changed_at IS NULL OR changed_at < ?)";

    @Test
    void staleAndDuplicateUpdatesCannotOverwriteNewerStateAcrossTransactions() throws Exception {
        Query tenantScopedQuery = CameraRepository.class.getMethod("updateStatus", UUID.class, UUID.class,
                CameraStatus.class, String.class, Instant.class).getAnnotation(Query.class);
        assertTrue(tenantScopedQuery.value().contains("c.lastStatusChangedAt < :changedAt"),
                "production tenant-scoped update must use the PostgreSQL-tested monotonic predicate");
        String url = System.getenv("EVENT_RELIABILITY_JDBC_URL");
        Assumptions.assumeTrue(url != null && url.matches(
                "jdbc:postgresql://127\\.0\\.0\\.1:[0-9]+/event_reliability_acceptance_[A-Za-z0-9_-]+"),
                "Set EVENT_RELIABILITY_JDBC_URL to a loopback-only disposable event_reliability_acceptance_* database");
        var dataSource = new DriverManagerDataSource(url,
                System.getenv().getOrDefault("EVENT_RELIABILITY_DB_USER", "postgres"),
                System.getenv().getOrDefault("EVENT_RELIABILITY_DB_PASSWORD", ""));
        var jdbc = new JdbcTemplate(dataSource);
        UUID cameraId = UUID.randomUUID();
        jdbc.execute("CREATE TABLE " + TABLE + " (camera_id UUID PRIMARY KEY, status TEXT NOT NULL, changed_at TIMESTAMPTZ)");
        jdbc.update("INSERT INTO " + TABLE + " (camera_id, status) VALUES (?, 'OFFLINE')", cameraId);
        try {
            Instant older = Instant.parse("2026-12-01T10:00:00Z");
            Instant newer = older.plusSeconds(1);
            CountDownLatch ready = new CountDownLatch(2);
            CountDownLatch start = new CountDownLatch(1);
            try (var executor = Executors.newFixedThreadPool(2)) {
                var oldWrite = executor.submit(() -> update(dataSource.getConnection(), cameraId, older, "OFFLINE", ready, start));
                var newWrite = executor.submit(() -> update(dataSource.getConnection(), cameraId, newer, "ONLINE", ready, start));
                ready.await();
                start.countDown();
                oldWrite.get();
                newWrite.get();
            }

            assertEquals("ONLINE", jdbc.queryForObject("SELECT status FROM " + TABLE + " WHERE camera_id = ?", String.class, cameraId));
            assertEquals(Timestamp.from(newer), jdbc.queryForObject("SELECT changed_at FROM " + TABLE + " WHERE camera_id = ?",
                    Timestamp.class, cameraId));
            assertEquals(0, jdbc.update(UPDATE, "ONLINE", Timestamp.from(newer), cameraId, Timestamp.from(newer)),
                    "redelivery after commit must not reapply the state change");

            Instant retryAt = newer.plusSeconds(1);
            try (Connection connection = dataSource.getConnection()) {
                connection.setAutoCommit(false);
                assertEquals(1, execute(connection, cameraId, retryAt, "ERROR"));
                connection.rollback();
            }
            assertEquals(1, jdbc.update(UPDATE, "ERROR", Timestamp.from(retryAt), cameraId, Timestamp.from(retryAt)),
                    "a rolled-back update must remain eligible for redelivery");
        } finally {
            jdbc.execute("DROP TABLE " + TABLE);
        }
    }

    private static int update(Connection connection, UUID cameraId, Instant at, String status,
            CountDownLatch ready, CountDownLatch start) throws Exception {
        try (connection) {
            connection.setAutoCommit(false);
            ready.countDown();
            start.await();
            int changed = execute(connection, cameraId, at, status);
            connection.commit();
            return changed;
        }
    }

    private static int execute(Connection connection, UUID cameraId, Instant at, String status) throws Exception {
        try (var statement = connection.prepareStatement(UPDATE)) {
            statement.setString(1, status);
            statement.setTimestamp(2, Timestamp.from(at));
            statement.setObject(3, cameraId);
            statement.setTimestamp(4, Timestamp.from(at));
            return statement.executeUpdate();
        }
    }
}
