package com.coltrack.kafka.ops;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.nio.channels.OverlappingFileLockException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.nio.file.attribute.PosixFilePermission;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;

/** Single-host, append-only, payload-free audit and replay-coordinate lock. */
final class ReplayAuditJournal implements AutoCloseable {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final TypeReference<Map<String, Object>> MAP = new TypeReference<>() {};
    private final Path path;
    private final FileChannel channel;
    private final FileLock lock;

    ReplayAuditJournal(Path path) throws IOException {
        this.path = path.toAbsolutePath().normalize();
        if (Files.isSymbolicLink(this.path) || !Files.isDirectory(this.path.getParent())) {
            throw new IOException("Audit path must be a regular file in an existing private directory");
        }
        ensurePrivateDirectory(this.path.getParent());
        boolean existed = Files.exists(this.path, LinkOption.NOFOLLOW_LINKS);
        if (existed && !Files.isRegularFile(this.path, LinkOption.NOFOLLOW_LINKS)) {
            throw new IOException("Audit path is not a regular file");
        }
        channel = FileChannel.open(this.path, StandardOpenOption.CREATE, StandardOpenOption.READ,
                StandardOpenOption.WRITE, LinkOption.NOFOLLOW_LINKS);
        if (!existed) setOwnerOnly(this.path);
        ensureOwnerOnly(this.path);
        try {
            lock = channel.tryLock();
        } catch (OverlappingFileLockException busy) {
            channel.close();
            throw new IOException("Another replay command holds the audit lock");
        }
        if (lock == null) {
            channel.close();
            throw new IOException("Another replay command holds the audit lock");
        }
    }

    boolean hasCoordinate(String coordinate) throws IOException {
        channel.force(false);
        for (String line : Files.readAllLines(path, StandardCharsets.UTF_8)) {
            if (line.isBlank()) continue;
            Map<String, Object> row;
            try {
                row = JSON.readValue(line, MAP);
            } catch (Exception malformed) {
                throw new IOException("Replay audit journal is malformed; refusing replay");
            }
            if (coordinate.equals(row.get("dltRecord"))) return true;
        }
        return false;
    }

    void append(String status, String dltRecord, String sourceTopic, int sourcePartition,
            long sourceOffset, String eventId, String tenantId, String operator, String ticket, int attempt)
            throws IOException {
        Map<String, Object> row = new LinkedHashMap<>();
        row.put("at", Instant.now().toString());
        row.put("status", status);
        row.put("dltRecord", dltRecord);
        row.put("sourceTopic", sourceTopic);
        row.put("sourcePartition", sourcePartition);
        row.put("sourceOffset", sourceOffset);
        row.put("eventId", eventId);
        row.put("tenantId", tenantId);
        row.put("operator", operator);
        row.put("ticket", ticket);
        row.put("attempt", attempt);
        byte[] encoded = (JSON.writeValueAsString(row) + "\n").getBytes(StandardCharsets.UTF_8);
        channel.position(channel.size());
        ByteBuffer buffer = ByteBuffer.wrap(encoded);
        while (buffer.hasRemaining()) channel.write(buffer);
        channel.force(true);
    }

    private static void setOwnerOnly(Path file) throws IOException {
        try {
            Files.setPosixFilePermissions(file, Set.of(PosixFilePermission.OWNER_READ,
                    PosixFilePermission.OWNER_WRITE));
        } catch (UnsupportedOperationException ignored) {
            // Non-POSIX platforms still use the JVM's exclusive file lock.
        }
    }

    private static void ensureOwnerOnly(Path file) throws IOException {
        try {
            Set<PosixFilePermission> permissions = Files.getPosixFilePermissions(file);
            if (permissions.stream().anyMatch(permission -> permission.name().startsWith("GROUP_")
                    || permission.name().startsWith("OTHERS_"))) {
                throw new IOException("Audit journal must be accessible only to its owner");
            }
        } catch (UnsupportedOperationException ignored) {
            // Non-POSIX deployments must use an ACL-restricted audit directory.
        }
    }

    private static void ensurePrivateDirectory(Path directory) throws IOException {
        try {
            Set<PosixFilePermission> permissions = Files.getPosixFilePermissions(directory);
            if (permissions.contains(PosixFilePermission.GROUP_WRITE)
                    || permissions.contains(PosixFilePermission.OTHERS_WRITE)) {
                throw new IOException("Audit directory must not be writable by group or other users");
            }
        } catch (UnsupportedOperationException ignored) {
            // Non-POSIX deployments must use an ACL-restricted audit directory.
        }
    }

    @Override
    public void close() throws IOException {
        lock.release();
        channel.close();
    }
}
