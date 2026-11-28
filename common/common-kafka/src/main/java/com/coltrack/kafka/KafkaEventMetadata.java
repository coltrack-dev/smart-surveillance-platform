package com.coltrack.kafka;

import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.UUID;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.header.Headers;
import org.apache.kafka.common.header.internals.RecordHeaders;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.slf4j.MDC;

/** Additive Kafka-header metadata. Payloads remain unchanged for old consumers. */
public record KafkaEventMetadata(
        UUID eventId,
        String eventType,
        int schemaVersion,
        UUID tenantId,
        UUID resourceId,
        String correlationId,
        UUID causationId,
        Instant createdAt,
        boolean legacy
) {
    public static final int CURRENT_SCHEMA_VERSION = 1;
    public static final String EVENT_ID = "eventId";
    public static final String EVENT_TYPE = "eventType";
    public static final String SCHEMA_VERSION = "schemaVersion";
    public static final String TENANT_ID = "tenantId";
    public static final String RESOURCE_ID = "resourceId";
    public static final String CAUSATION_ID = "causationId";
    public static final String CREATED_AT = "eventCreatedAt";

    public static KafkaEventMetadata create(Object event, UUID resourceId, UUID tenantId,
            UUID causationId, Instant createdAt) {
        return create(event, resourceId, tenantId, causationId, createdAt, null);
    }

    public static KafkaEventMetadata create(Object event, UUID resourceId, UUID tenantId,
            UUID causationId, Instant createdAt, String inheritedCorrelationId) {
        UUID eventId = event instanceof com.coltrack.events.StreamStartedEvent e ? e.eventId()
                : event instanceof com.coltrack.events.StreamStoppedEvent e ? e.eventId()
                : event instanceof com.coltrack.events.StreamFailedEvent e ? e.eventId()
                : event instanceof com.coltrack.events.StreamReconnectingEvent e ? e.eventId()
                : UUID.randomUUID();
        String correlationId = MDC.get(KafkaHeaders.CORRELATION_ID);
        if (inheritedCorrelationId != null && !inheritedCorrelationId.isBlank()) correlationId = inheritedCorrelationId;
        if (correlationId == null || correlationId.isBlank()) correlationId = eventId.toString();
        return new KafkaEventMetadata(eventId, event.getClass().getSimpleName(), CURRENT_SCHEMA_VERSION,
                tenantId, resourceId, correlationId, causationId, createdAt, false);
    }

    public static <T> ProducerRecord<String, T> record(String topic, String key, T value,
            KafkaEventMetadata metadata) {
        RecordHeaders headers = new RecordHeaders();
        put(headers, EVENT_ID, metadata.eventId().toString());
        put(headers, EVENT_TYPE, metadata.eventType());
        put(headers, SCHEMA_VERSION, Integer.toString(metadata.schemaVersion()));
        if (metadata.tenantId() != null) put(headers, TENANT_ID, metadata.tenantId().toString());
        put(headers, RESOURCE_ID, metadata.resourceId().toString());
        put(headers, KafkaHeaders.CORRELATION_ID, metadata.correlationId());
        if (metadata.causationId() != null) put(headers, CAUSATION_ID, metadata.causationId().toString());
        put(headers, CREATED_AT, metadata.createdAt().toString());
        return new ProducerRecord<>(topic, null, key, value, headers);
    }

    public static KafkaEventMetadata from(ConsumerRecord<?, ?> record) {
        Headers headers = record.headers();
        String version = read(headers, SCHEMA_VERSION);
        String correlationId = read(headers, KafkaHeaders.CORRELATION_ID);
        if (version == null) {
            if (headers.lastHeader(EVENT_ID) != null || headers.lastHeader(EVENT_TYPE) != null
                    || headers.lastHeader(TENANT_ID) != null || headers.lastHeader(RESOURCE_ID) != null
                    || headers.lastHeader(CAUSATION_ID) != null || headers.lastHeader(CREATED_AT) != null) {
                throw new InvalidEventMetadataException();
            }
            // Existing correlation-only records remain legacy payloads.
            return new KafkaEventMetadata(null, null, 0, null, null, correlationId,
                    null, null, true);
        }
        try {
            int parsedVersion = Integer.parseInt(version);
            if (parsedVersion != CURRENT_SCHEMA_VERSION) {
                throw new UnsupportedSchemaVersionException(parsedVersion);
            }
            UUID eventId = UUID.fromString(required(headers, EVENT_ID));
            String eventType = required(headers, EVENT_TYPE);
            UUID resourceId = UUID.fromString(required(headers, RESOURCE_ID));
            String tenant = read(headers, TENANT_ID);
            String cause = read(headers, CAUSATION_ID);
            Instant createdAt = Instant.parse(required(headers, CREATED_AT));
            if (correlationId == null || correlationId.isBlank()) throw new IllegalArgumentException();
            return new KafkaEventMetadata(eventId, eventType, parsedVersion,
                    tenant == null ? null : UUID.fromString(tenant), resourceId,
                    correlationId, cause == null ? null : UUID.fromString(cause), createdAt, false);
        } catch (UnsupportedSchemaVersionException e) {
            throw e;
        } catch (RuntimeException e) {
            // Do not include header values in errors; some deployments may have malformed/sensitive data.
            throw new InvalidEventMetadataException();
        }
    }

    private static String required(Headers headers, String name) {
        String value = read(headers, name);
        if (value == null || value.isBlank()) throw new IllegalArgumentException();
        return value;
    }

    private static String read(Headers headers, String name) {
        var header = headers.lastHeader(name);
        return header == null ? null : new String(header.value(), StandardCharsets.UTF_8);
    }

    private static void put(Headers headers, String name, String value) {
        headers.add(name, value.getBytes(StandardCharsets.UTF_8));
    }

    public static final class UnsupportedSchemaVersionException extends RuntimeException {
        public UnsupportedSchemaVersionException(int version) { super("Unsupported Kafka event schema version: " + version); }
    }

    public static final class InvalidEventMetadataException extends RuntimeException {
        public InvalidEventMetadataException() { super("Invalid Kafka event metadata"); }
    }
}
