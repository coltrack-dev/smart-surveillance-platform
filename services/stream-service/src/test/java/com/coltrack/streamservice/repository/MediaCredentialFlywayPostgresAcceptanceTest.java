package com.coltrack.streamservice.repository;

import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

@EnabledIfEnvironmentVariable(named = "MEDIA_CREDENTIAL_FLYWAY_PG_URL", matches = ".+")
class MediaCredentialFlywayPostgresAcceptanceTest {
    @Test
    void flywayAppliesExistingStreamMigrationsThroughV6OnPostgres() {
        String url = System.getenv("MEDIA_CREDENTIAL_FLYWAY_PG_URL");
        String user = System.getenv().getOrDefault("MEDIA_CREDENTIAL_FLYWAY_PG_USER", "stream_migrator");
        String password = System.getenv().getOrDefault("MEDIA_CREDENTIAL_FLYWAY_PG_PASSWORD", "");

        Flyway.configure()
                .dataSource(url, user, password)
                .locations("classpath:db/migration")
                .table("flyway_stream_schema_history")
                .load()
                .migrate();

        JdbcTemplate jdbc = new JdbcTemplate(new DriverManagerDataSource(url, user, password));
        assertTrue(Boolean.TRUE.equals(jdbc.queryForObject(
                "SELECT to_regclass('public.media_credentials') IS NOT NULL", Boolean.class)));
        assertEquals("6", jdbc.queryForObject("SELECT version FROM flyway_stream_schema_history WHERE success ORDER BY installed_rank DESC LIMIT 1", String.class));
        assertEquals(6, jdbc.queryForObject("SELECT count(*) FROM flyway_stream_schema_history WHERE success", Integer.class));
    }
}
