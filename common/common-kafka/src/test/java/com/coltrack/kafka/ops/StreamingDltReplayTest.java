package com.coltrack.kafka.ops;

import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Properties;
import java.util.UUID;
import java.time.Duration;
import java.util.List;
import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.producer.KafkaProducer;
import org.apache.kafka.clients.producer.ProducerConfig;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.TopicPartition;
import org.apache.kafka.common.header.internals.RecordHeaders;
import org.apache.kafka.common.record.TimestampType;
import org.apache.kafka.common.serialization.ByteArrayDeserializer;
import org.apache.kafka.common.serialization.ByteArraySerializer;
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
    void configuresAuthenticatedBrokerAccessForReplayWithoutWeakCredentials() {
        String password = "SyntheticAcceptanceCredential_0123456789abcdef";
        Properties properties = new Properties();

        StreamingDltReplay.configureSasl(properties, password);

        assertEquals("SASL_PLAINTEXT", properties.getProperty("security.protocol"));
        assertEquals("PLAIN", properties.getProperty("sasl.mechanism"));
        assertTrue(properties.getProperty("sasl.jaas.config").contains("username=\"dlt_operator\""));
        assertTrue(properties.getProperty("sasl.jaas.config").contains(password));
        assertThrows(IllegalArgumentException.class,
                () -> StreamingDltReplay.configureSasl(new Properties(), "weak"));
    }

    @Test
    void replaysDltRecordThroughAuthenticatedOperatorPrincipalWhenBrokerIsConfigured() throws Exception {
        String bootstrap = System.getenv("PHASE37D_KAFKA_BOOTSTRAP");
        String adminPassword = System.getenv("STREAMING_KAFKA_ADMIN_PASSWORD");
        String operatorPassword = System.getenv("STREAMING_KAFKA_DLT_OPERATOR_PASSWORD");
        if (bootstrap == null || adminPassword == null || operatorPassword == null) {
            org.junit.jupiter.api.Assumptions.abort("Set isolated Phase 3.7D Kafka acceptance configuration");
        }

        UUID eventId = UUID.randomUUID(), tenantId = UUID.randomUUID(), cameraId = UUID.randomUUID();
        var headers = new RecordHeaders();
        headers.add(KafkaHeaders.DLT_ORIGINAL_TOPIC, "camera.events".getBytes(StandardCharsets.UTF_8));
        headers.add(KafkaHeaders.DLT_ORIGINAL_PARTITION, "0".getBytes(StandardCharsets.UTF_8));
        headers.add(KafkaHeaders.DLT_ORIGINAL_OFFSET, "7".getBytes(StandardCharsets.UTF_8));
        headers.add("eventId", eventId.toString().getBytes(StandardCharsets.UTF_8));
        headers.add("eventType", "CameraUpdatedEvent".getBytes(StandardCharsets.UTF_8));
        headers.add("schemaVersion", "1".getBytes(StandardCharsets.UTF_8));
        headers.add("resourceId", cameraId.toString().getBytes(StandardCharsets.UTF_8));
        headers.add("tenantId", tenantId.toString().getBytes(StandardCharsets.UTF_8));
        headers.add("correlationId", "phase37d-acceptance".getBytes(StandardCharsets.UTF_8));
        headers.add("eventCreatedAt", "2026-12-03T00:00:00Z".getBytes(StandardCharsets.UTF_8));
        byte[] key = cameraId.toString().getBytes(StandardCharsets.UTF_8);
        byte[] value = "{\"cameraId\":\"synthetic-acceptance\"}".getBytes(StandardCharsets.UTF_8);

        Properties adminProducerProperties = saslProperties("streaming_admin", adminPassword);
        adminProducerProperties.put(ProducerConfig.BOOTSTRAP_SERVERS_CONFIG, bootstrap);
        adminProducerProperties.put(ProducerConfig.KEY_SERIALIZER_CLASS_CONFIG, ByteArraySerializer.class.getName());
        adminProducerProperties.put(ProducerConfig.VALUE_SERIALIZER_CLASS_CONFIG, ByteArraySerializer.class.getName());
        adminProducerProperties.put(ProducerConfig.ACKS_CONFIG, "all");
        adminProducerProperties.put(ProducerConfig.ENABLE_IDEMPOTENCE_CONFIG, "true");
        long dltOffset;
        try (KafkaProducer<byte[], byte[]> producer = new KafkaProducer<>(adminProducerProperties)) {
            dltOffset = producer.send(new ProducerRecord<>("camera.events.DLT", 0, null, key, value, headers))
                    .get(Duration.ofSeconds(10).toMillis(), java.util.concurrent.TimeUnit.MILLISECONDS).offset();
        }

        String osUser = ProcessHandle.current().info().user().orElseThrow();
        var allowlist = tempDir.resolve("operators.txt");
        Files.writeString(allowlist, osUser + "\n");
        Files.setPosixFilePermissions(allowlist, java.util.Set.of(
                java.nio.file.attribute.PosixFilePermission.OWNER_READ,
                java.nio.file.attribute.PosixFilePermission.OWNER_WRITE));
        var audit = tempDir.resolve("replay-audit.jsonl");

        Properties verifyProperties = saslProperties("streaming_admin", adminPassword);
        verifyProperties.put(ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, bootstrap);
        verifyProperties.put(ConsumerConfig.GROUP_ID_CONFIG, "phase37d-verify-" + UUID.randomUUID());
        verifyProperties.put(ConsumerConfig.ENABLE_AUTO_COMMIT_CONFIG, "false");
        verifyProperties.put(ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "none");
        verifyProperties.put(ConsumerConfig.KEY_DESERIALIZER_CLASS_CONFIG, ByteArrayDeserializer.class.getName());
        verifyProperties.put(ConsumerConfig.VALUE_DESERIALIZER_CLASS_CONFIG, ByteArrayDeserializer.class.getName());
        var sourcePartition = new TopicPartition("camera.events", 0);
        long nextSourceOffset;
        try (KafkaConsumer<byte[], byte[]> verifier = new KafkaConsumer<>(verifyProperties)) {
            verifier.assign(List.of(sourcePartition));
            verifier.seekToEnd(List.of(sourcePartition));
            nextSourceOffset = verifier.position(sourcePartition);

            var options = java.util.Map.of("bootstrap-servers", bootstrap, "dlt-topic", "camera.events.DLT",
                    "partition", "0", "offset", Long.toString(dltOffset), "event-id", eventId.toString(),
                    "operator", osUser, "ticket", "PHASE37D-ACCEPT", "operators-file", allowlist.toString(),
                    "audit-file", audit.toString());
            var result = StreamingDltReplay.replay(options);
            assertEquals(eventId.toString(), result.eventId());
            assertEquals("camera.events", result.sourceTopic());

            verifier.seek(sourcePartition, nextSourceOffset);
            long deadline = System.nanoTime() + Duration.ofSeconds(10).toNanos();
            ConsumerRecord<byte[], byte[]> replayed = null;
            while (System.nanoTime() < deadline && replayed == null) {
                for (var record : verifier.poll(Duration.ofMillis(250))) {
                    if (record.offset() == nextSourceOffset) replayed = record;
                }
            }
            assertNotNull(replayed, "operator replay did not publish a source record");
            assertArrayEquals(key, replayed.key());
            assertArrayEquals(value, replayed.value());
            assertTrue(Files.readString(audit).contains("PUBLISHED"));
            assertThrows(SecurityException.class, () -> StreamingDltReplay.authorize("unauthorized", allowlist));
        }
    }

    private static Properties saslProperties(String user, String password) {
        Properties properties = new Properties();
        properties.put("security.protocol", "SASL_PLAINTEXT");
        properties.put("sasl.mechanism", "PLAIN");
        properties.put("sasl.jaas.config", "org.apache.kafka.common.security.plain.PlainLoginModule required username=\""
                + user + "\" password=\"" + password + "\";");
        return properties;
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
