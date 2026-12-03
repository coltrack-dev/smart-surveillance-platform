package com.coltrack.streamservice.service;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.jdbc.datasource.DriverManagerDataSource;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.Mockito.mock;

@EnabledIfEnvironmentVariable(named = "STREAM_MANAGER_OWNERSHIP_PG_URL", matches = ".+")
class StreamManagerOwnershipLockPostgresAcceptanceTest {
    @Test
    void onlyOneStreamManagerOwnsThePostgresSessionLockUntilRelease() {
        var dataSource = new DriverManagerDataSource(
                System.getenv("STREAM_MANAGER_OWNERSHIP_PG_URL"),
                System.getenv().getOrDefault("STREAM_MANAGER_OWNERSHIP_PG_USER", "stream_runtime"),
                System.getenv().getOrDefault("STREAM_MANAGER_OWNERSHIP_PG_PASSWORD", ""));
        var context = mock(ConfigurableApplicationContext.class);
        var first = new StreamManagerOwnershipLock(dataSource, context);
        var second = new StreamManagerOwnershipLock(dataSource, context);

        try {
            first.acquire();
            assertDoesNotThrow(first::assertOwned);
            assertThrows(IllegalStateException.class, second::acquire);
            first.release();
            assertDoesNotThrow(second::acquire);
            assertDoesNotThrow(second::assertOwned);
        } finally {
            first.release();
            second.release();
        }
    }
}
