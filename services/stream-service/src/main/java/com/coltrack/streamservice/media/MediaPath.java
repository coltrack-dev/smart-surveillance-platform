package com.coltrack.streamservice.media;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.regex.Pattern;

/** Canonical MediaMTX paths and the bounded UUID-only compatibility alias. */
public final class MediaPath {
    private static final Pattern UUID_SEGMENT = Pattern.compile(
            "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}");

    private MediaPath() {}

    public static String canonical(UUID persistedTenantId, UUID cameraId) {
        if (persistedTenantId == null || cameraId == null) {
            throw new IllegalArgumentException("Persisted tenant and camera IDs are required");
        }
        return persistedTenantId + "/" + cameraId;
    }

    public static String legacy(UUID cameraId) {
        if (cameraId == null) throw new IllegalArgumentException("Camera ID is required");
        return cameraId.toString();
    }

    public static String publishPath(UUID persistedTenantId, UUID cameraId) {
        return persistedTenantId == null ? legacy(cameraId) : canonical(persistedTenantId, cameraId);
    }

    /** Canonical is always tried first; a tenant-owned Camera gets one UUID-only read fallback. */
    public static List<String> readCandidates(UUID persistedTenantId, UUID cameraId) {
        if (persistedTenantId == null) return List.of(legacy(cameraId));
        List<String> paths = new ArrayList<>(2);
        paths.add(canonical(persistedTenantId, cameraId));
        paths.add(legacy(cameraId));
        return List.copyOf(paths);
    }

    /** Validates an upstream path against the owner and Camera loaded from persisted state. */
    public static String resolveReadPath(String candidate, UUID persistedTenantId, UUID cameraId,
                                         boolean allowLegacyAlias) {
        Parsed parsed = parse(candidate);
        if (!cameraId.equals(parsed.cameraId())) {
            throw new IllegalArgumentException("Media path does not match the persisted Camera");
        }
        if (parsed.legacy()) {
            if (!allowLegacyAlias) throw new IllegalArgumentException("Legacy media path is not enabled");
            return legacy(cameraId);
        }
        if (persistedTenantId == null || !persistedTenantId.equals(parsed.tenantId())) {
            throw new IllegalArgumentException("Media path does not match the persisted tenant owner");
        }
        return canonical(persistedTenantId, cameraId);
    }

    /** Accepts one UUID for the legacy alias or exactly tenantUUID/cameraUUID. */
    public static Parsed parse(String path) {
        if (path == null || path.isBlank() || path.startsWith("/") || path.endsWith("/")) {
            throw new IllegalArgumentException("Malformed MediaMTX path");
        }
        String[] parts = path.split("/", -1);
        if (parts.length == 1) return new Parsed(null, parseUuid(parts[0]), true);
        if (parts.length != 2) throw new IllegalArgumentException("Malformed MediaMTX path");
        return new Parsed(parseUuid(parts[0]), parseUuid(parts[1]), false);
    }

    private static UUID parseUuid(String value) {
        if (!UUID_SEGMENT.matcher(value).matches()) throw new IllegalArgumentException("Malformed MediaMTX path");
        return UUID.fromString(value);
    }

    public record Parsed(UUID tenantId, UUID cameraId, boolean legacy) {}
}
