package com.coltrack.kafka;

import static org.junit.jupiter.api.Assertions.*;

import com.coltrack.events.CameraDeletedEvent;
import java.time.Instant;
import java.util.UUID;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.common.header.internals.RecordHeaders;
import org.apache.kafka.common.header.Headers;
import org.apache.kafka.common.record.TimestampType;
import org.junit.jupiter.api.Test;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.datatype.jsr310.JavaTimeModule;

class KafkaEventMetadataTest {
    @Test
    void versionedHeadersRoundTripAndPreservePayloadJsonContract() throws Exception {
        UUID cameraId = UUID.randomUUID(), tenantId = UUID.randomUUID();
        CameraDeletedEvent payload = new CameraDeletedEvent(cameraId, Instant.parse("2026-01-01T00:00:00Z"), tenantId);
        UUID causeId = UUID.randomUUID();
        KafkaEventMetadata metadata = KafkaEventMetadata.create(payload, cameraId, tenantId, causeId, payload.deletedAt(), "corr-1");
        var record = KafkaEventMetadata.record("camera.events", cameraId.toString(), payload, metadata);
        var received = received(record.topic(), record.key(), record.value(), record.headers());

        KafkaEventMetadata decoded = KafkaEventMetadata.from(received);
        assertFalse(decoded.legacy());
        assertEquals(cameraId, decoded.resourceId());
        assertEquals(tenantId, decoded.tenantId());
        assertEquals("corr-1", decoded.correlationId());
        assertEquals(causeId, decoded.causationId());
        assertEquals(payload, received.value());

        ObjectMapper mapper = new ObjectMapper().registerModule(new JavaTimeModule());
        String json = mapper.writeValueAsString(payload);
        assertEquals(payload, mapper.readValue(json, CameraDeletedEvent.class));
        assertFalse(json.contains("schemaVersion"));
    }

    @Test
    void absentVersionTreatsExistingPayloadAsLegacyIncludingCorrelationOnly() {
        RecordHeaders headers = new RecordHeaders();
        headers.add(KafkaHeaders.CORRELATION_ID, "historic-correlation".getBytes());
        ConsumerRecord<String, Object> record = received("camera.events", "key", new Object(), headers);
        KafkaEventMetadata decoded = KafkaEventMetadata.from(record);
        assertTrue(decoded.legacy());
        assertEquals("historic-correlation", decoded.correlationId());
    }

    @Test
    void existingLegacyJacksonPayloadDeserializesWithoutEnvelopeFields() throws Exception {
        UUID cameraId = UUID.randomUUID(), tenantId = UUID.randomUUID();
        Instant deletedAt = Instant.parse("2025-12-31T23:59:59Z");
        String legacyJson = "{\"cameraId\":\"" + cameraId + "\",\"deletedAt\":\"" + deletedAt
                + "\",\"tenantId\":\"" + tenantId + "\"}";
        ObjectMapper mapper = new ObjectMapper().registerModule(new JavaTimeModule());

        CameraDeletedEvent legacy = mapper.readValue(legacyJson, CameraDeletedEvent.class);

        assertEquals(new CameraDeletedEvent(cameraId, deletedAt, tenantId), legacy);
    }

    @Test
    void rejectsUnsupportedAndPartialMetadataWithoutEchoingValues() {
        RecordHeaders unsupported = new RecordHeaders();
        unsupported.add(KafkaEventMetadata.SCHEMA_VERSION, "99".getBytes());
        var future = received("camera.events", "key", new Object(), unsupported);
        var versionError = assertThrows(KafkaEventMetadata.UnsupportedSchemaVersionException.class,
                () -> KafkaEventMetadata.from(future));
        assertFalse(versionError.getMessage().contains("secret"));

        RecordHeaders partial = new RecordHeaders();
        partial.add(KafkaEventMetadata.TENANT_ID, "tenant-secret".getBytes());
        var malformed = received("camera.events", "key", new Object(), partial);
        var metadataError = assertThrows(KafkaEventMetadata.InvalidEventMetadataException.class,
                () -> KafkaEventMetadata.from(malformed));
        assertFalse(metadataError.getMessage().contains("tenant-secret"));
    }

    private static <T> ConsumerRecord<String, T> received(String topic, String key, T value, Headers headers) {
        return new ConsumerRecord<>(topic, 0, 0L, 0L, TimestampType.CREATE_TIME,
                -1, -1, key, value, headers, java.util.Optional.empty());
    }
}
