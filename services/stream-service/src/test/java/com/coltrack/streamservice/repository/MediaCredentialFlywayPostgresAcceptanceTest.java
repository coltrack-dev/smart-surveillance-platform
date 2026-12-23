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
    void flywayAppliesExistingStreamMigrationsThroughV7OnPostgres() {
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
        assertEquals("7", jdbc.queryForObject("SELECT version FROM flyway_stream_schema_history WHERE success ORDER BY installed_rank DESC LIMIT 1", String.class));
        assertEquals(7, jdbc.queryForObject("SELECT count(*) FROM flyway_stream_schema_history WHERE success", Integer.class));
        assertTrue(Boolean.TRUE.equals(jdbc.queryForObject(
                "SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='media_credentials' AND column_name='session_epoch')", Boolean.class)));
        assertTrue(Boolean.TRUE.equals(jdbc.queryForObject(
                "SELECT to_regclass('public.media_credential_sessions') IS NOT NULL", Boolean.class)));
    }
}
