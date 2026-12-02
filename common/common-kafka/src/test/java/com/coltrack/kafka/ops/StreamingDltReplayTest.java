package com.coltrack.kafka.ops;

import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.UUID;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.common.header.internals.RecordHeaders;
import org.apache.kafka.common.record.TimestampType;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.kafka.support.KafkaHeaders;

import static org.junit.jupiter.api.Assertions.*;

class StreamingDltReplayTest {
    @TempDir java.nio.file.Path tempDir;

    @Test
    void acceptsOnlyTenantBoundLifecycleRecordsWithMatchingDltOrigin() {
        UUID eventId = UUID.randomUUID(), tenantId = UUID.randomUUID(), cameraId = UUID.randomUUID();
        var record = record("camera.events", 0, 12, eventId, tenantId, cameraId, 0);

        var validated = StreamingDltReplay.validate(record, "camera.events", 0, eventId);

        assertEquals(eventId, validated.eventId());
        assertEquals(tenantId, validated.tenantId());
        assertEquals(1, validated.attempt());
        assertEquals(12, validated.sourceOffset());
    }

    @Test
    void rejectsMismatchedEventIdentityTenantlessRecordsAndUnexpectedOrigin() {
        UUID eventId = UUID.randomUUID(), tenantId = UUID.randomUUID(), cameraId = UUID.randomUUID();
        var valid = record("camera.events", 0, 12, eventId, tenantId, cameraId, 0);
        assertThrows(IllegalArgumentException.class,
                () -> StreamingDltReplay.validate(valid, "camera.events", 0, UUID.randomUUID()));
        assertThrows(IllegalArgumentException.class,
                () -> StreamingDltReplay.validate(record("stream.events", 0, 12, eventId, tenantId, cameraId, 0),
                        "camera.events", 0, eventId));
        assertThrows(IllegalArgumentException.class,
                () -> StreamingDltReplay.validate(record("camera.events", 0, 12, eventId, null, cameraId, 0),
                        "camera.events", 0, eventId));
    }

    @Test
    void hardCapsReplayAttemptsAndAllowsOnlyTheStreamingDltTopics() {
        UUID eventId = UUID.randomUUID(), tenantId = UUID.randomUUID(), cameraId = UUID.randomUUID();
        assertThrows(IllegalArgumentException.class,
                () -> StreamingDltReplay.validate(record("camera.events", 0, 12, eventId, tenantId, cameraId, 3),
                        "camera.events", 0, eventId));
        assertThrows(IllegalArgumentException.class, () -> StreamingDltReplay.validate(
                record("recording.events", 0, 12, eventId, tenantId, cameraId, 0),
                "recording.events", 0, eventId));
    }

    @Test
    void requiresCurrentOsIdentityInExplicitAllowlistAndRefusesDuplicateCoordinates() throws Exception {
        String osUser = ProcessHandle.current().info().user().orElseThrow();
        var allowlist = tempDir.resolve("operators.txt");
        Files.writeString(allowlist, osUser + "\n");
        Files.setPosixFilePermissions(allowlist, java.util.Set.of(
                java.nio.file.attribute.PosixFilePermission.OWNER_READ,
                java.nio.file.attribute.PosixFilePermission.OWNER_WRITE));
        StreamingDltReplay.authorize(osUser, allowlist);
        assertThrows(SecurityException.class, () -> StreamingDltReplay.authorize("other-operator", allowlist));

        var journalPath = tempDir.resolve("audit.jsonl");
        try (ReplayAuditJournal journal = new ReplayAuditJournal(journalPath)) {
            assertFalse(journal.hasCoordinate("camera.events.DLT:0:12"));
            journal.append("STARTED", "camera.events.DLT:0:12", "camera.events", 0, 4,
                    UUID.randomUUID().toString(), UUID.randomUUID().toString(), osUser, "CHG-123", 1);
            assertTrue(journal.hasCoordinate("camera.events.DLT:0:12"));
            String audit = Files.readString(journalPath);
            assertFalse(audit.contains("payload"));
        }
    }

    private static ConsumerRecord<byte[], byte[]> record(String originalTopic, int partition, long offset,
            UUID eventId, UUID tenantId, UUID cameraId, int replayCount) {
        RecordHeaders headers = new RecordHeaders();
        headers.add(KafkaHeaders.DLT_ORIGINAL_TOPIC, originalTopic.getBytes(StandardCharsets.UTF_8));
        headers.add(KafkaHeaders.DLT_ORIGINAL_PARTITION, ByteBuffer.allocate(Integer.BYTES).putInt(partition).array());
        headers.add(KafkaHeaders.DLT_ORIGINAL_OFFSET, ByteBuffer.allocate(Long.BYTES).putLong(offset).array());
        headers.add("eventId", eventId.toString().getBytes(StandardCharsets.UTF_8));
        headers.add("eventType", "CameraUpdatedEvent".getBytes(StandardCharsets.UTF_8));
        headers.add("schemaVersion", "1".getBytes(StandardCharsets.UTF_8));
        headers.add("resourceId", cameraId.toString().getBytes(StandardCharsets.UTF_8));
        if (tenantId != null) headers.add("tenantId", tenantId.toString().getBytes(StandardCharsets.UTF_8));
        headers.add("correlationId", "corr-1".getBytes(StandardCharsets.UTF_8));
        headers.add("eventCreatedAt", "2026-12-02T00:00:00Z".getBytes(StandardCharsets.UTF_8));
        if (replayCount > 0) headers.add("f2-replay-count", Integer.toString(replayCount).getBytes(StandardCharsets.UTF_8));
        return new ConsumerRecord<>(originalTopic + ".DLT", partition, 45L, 0L, TimestampType.CREATE_TIME,
                -1, -1, cameraId.toString().getBytes(StandardCharsets.UTF_8),
                "{}".getBytes(StandardCharsets.UTF_8), headers, java.util.Optional.empty());
    }
}
