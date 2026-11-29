package com.coltrack.streamservice.media;

import org.junit.jupiter.api.Test;

import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;

class MediaPathTest {
    @Test
    void canonicalPathsUsePersistedTenantAndCameraIdentifiers() {
        UUID tenantA = UUID.randomUUID(), tenantB = UUID.randomUUID(), camera = UUID.randomUUID();

        assertEquals(tenantA + "/" + camera, MediaPath.canonical(tenantA, camera));
        assertEquals(tenantB + "/" + camera, MediaPath.canonical(tenantB, camera));
        assertNotEquals(MediaPath.canonical(tenantA, camera), MediaPath.canonical(tenantB, camera));
    }

    @Test
    void parseNormalizesCanonicalAndLegacyUuidSegments() {
        UUID tenant = UUID.randomUUID(), camera = UUID.randomUUID();
        String upper = (tenant + "/" + camera).toUpperCase();

        assertEquals(tenant + "/" + camera,
                MediaPath.resolveReadPath(upper, tenant, camera, false));
        assertEquals(camera.toString(), MediaPath.resolveReadPath(camera.toString().toUpperCase(), tenant, camera, true));
        assertEquals(camera, MediaPath.parse(camera.toString()).cameraId());
    }

    @Test
    void callerTenantAndCameraSubstitutionAreRejected() {
        UUID tenantA = UUID.randomUUID(), tenantB = UUID.randomUUID();
        UUID cameraA = UUID.randomUUID(), cameraB = UUID.randomUUID();

        assertThrows(IllegalArgumentException.class,
                () -> MediaPath.resolveReadPath(MediaPath.canonical(tenantB, cameraA), tenantA, cameraA, true));
        assertThrows(IllegalArgumentException.class,
                () -> MediaPath.resolveReadPath(MediaPath.canonical(tenantA, cameraB), tenantA, cameraA, true));
    }

    @Test
    void legacyUuidAliasRequiresExplicitBoundedCompatibilityAndMatchingCamera() {
        UUID tenant = UUID.randomUUID(), camera = UUID.randomUUID();

        assertThrows(IllegalArgumentException.class,
                () -> MediaPath.resolveReadPath(camera.toString(), tenant, camera, false));
        assertThrows(IllegalArgumentException.class,
                () -> MediaPath.resolveReadPath(UUID.randomUUID().toString(), tenant, camera, true));
        assertEquals(java.util.List.of(tenant + "/" + camera, camera.toString()),
                MediaPath.readCandidates(tenant, camera));
        assertEquals(java.util.List.of(camera.toString()), MediaPath.readCandidates(null, camera));
    }

    @Test
    void malformedAndTraversalPathsAreRejected() {
        UUID tenant = UUID.randomUUID(), camera = UUID.randomUUID();
        for (String path : new String[]{"", "/" + camera, camera + "/", "../" + camera,
                tenant + "/../" + camera, tenant + "/" + camera + "/segment.ts",
                "1-1-1-1-1", tenant + "//" + camera, tenant + "/" + camera + "?x=1"}) {
            assertThrows(IllegalArgumentException.class, () -> MediaPath.parse(path), path);
        }
    }
}
