package com.coltrack.streamservice.repository;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;

import java.sql.Timestamp;
import java.time.Instant;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;

class StreamConsumerLeaseRepositoryTest {
    private JdbcTemplate jdbc;
    private StreamConsumerLeaseRepository repository;

    @BeforeEach
    void setUp() {
        var dataSource = new DriverManagerDataSource(
                "jdbc:h2:mem:stream-consumer-leases;DB_CLOSE_DELAY=-1;MODE=PostgreSQL", "sa", "");
        jdbc = new JdbcTemplate(dataSource);
        jdbc.execute("DROP ALL OBJECTS");
        jdbc.execute("""
                CREATE TABLE stream_consumer_leases (
                    camera_id UUID NOT NULL,
                    consumer_id VARCHAR(160) NOT NULL,
                    consumer_type VARCHAR(40) NOT NULL,
                    tenant_id UUID,
                    created_at TIMESTAMP NOT NULL,
                    PRIMARY KEY (camera_id, consumer_id)
                )
                """);
        repository = new StreamConsumerLeaseRepository(jdbc);
    }

    @Test
    void restartCleanupRemovesOnlyUnownedLegacyLeases() {
        UUID camera = UUID.randomUUID();
        UUID tenant = UUID.randomUUID();
        Timestamp now = Timestamp.from(Instant.now());
        insert(camera, "legacy-unowned", "LEGACY", null, now);
        insert(camera, "legacy-tenant-owned", "LEGACY", tenant, now);
        insert(camera, "broadcast-unowned", "BROADCAST", null, now);
        insert(camera, "broadcast-tenant-owned", "BROADCAST", tenant, now);

        repository.releaseLegacyLeases();

        assertEquals(0, count("legacy-unowned"));
        assertEquals(1, count("legacy-tenant-owned"));
        assertEquals(1, count("broadcast-unowned"));
        assertEquals(1, count("broadcast-tenant-owned"));
    }

    private void insert(UUID camera, String consumer, String type, UUID tenant, Timestamp createdAt) {
        jdbc.update("INSERT INTO stream_consumer_leases (camera_id, consumer_id, consumer_type, tenant_id, created_at) "
                        + "VALUES (?, ?, ?, ?, ?)", camera, consumer, type, tenant, createdAt);
    }

    private int count(String consumer) {
        return jdbc.queryForObject("SELECT COUNT(*) FROM stream_consumer_leases WHERE consumer_id = ?",
                Integer.class, consumer);
    }
}
