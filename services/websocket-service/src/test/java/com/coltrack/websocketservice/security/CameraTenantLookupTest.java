package com.coltrack.websocketservice.security;

import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.ResultSetExtractor;

import java.util.Optional;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class CameraTenantLookupTest {
    @Test
    void resolvesOwnershipThroughRestrictedDatabaseFunction() {
        JdbcTemplate jdbc = mock(JdbcTemplate.class);
        UUID cameraId = UUID.randomUUID();
        UUID tenantId = UUID.randomUUID();
        when(jdbc.query(eq("SELECT public.resolve_camera_tenant(?)"),
                org.mockito.ArgumentMatchers.<ResultSetExtractor<Optional<UUID>>>any(), eq(cameraId)))
                .thenReturn(Optional.of(tenantId));

        assertEquals(Optional.of(tenantId), new CameraTenantLookup(jdbc).findAssignedTenant(cameraId));
        verify(jdbc).query(eq("SELECT public.resolve_camera_tenant(?)"),
                org.mockito.ArgumentMatchers.<ResultSetExtractor<Optional<UUID>>>any(), eq(cameraId));
    }
}
