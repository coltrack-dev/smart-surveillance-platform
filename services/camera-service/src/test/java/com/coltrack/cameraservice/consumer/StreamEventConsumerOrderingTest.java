package com.coltrack.cameraservice.consumer;

import com.coltrack.cameraservice.entity.CameraStatus;
import com.coltrack.cameraservice.service.CameraStatusService;
import com.coltrack.events.StreamStoppedEvent;
import com.coltrack.kafka.KafkaEventMetadata;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.common.record.TimestampType;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Instant;
import java.util.UUID;

import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;

class StreamEventConsumerOrderingTest {
    @Test
    void forwardsSourceTimestampSoStatusPersistenceCanRejectRedeliveryAndStaleEvents() {
        CameraStatusService statuses = mock(CameraStatusService.class);
        StreamEventConsumer consumer = new StreamEventConsumer(statuses);
        ReflectionTestUtils.setField(consumer, "securityMode", "oidc");
        UUID cameraId = UUID.randomUUID(), tenantId = UUID.randomUUID();
        Instant stoppedAt = Instant.parse("2026-12-01T10:00:00Z");
        StreamStoppedEvent event = new StreamStoppedEvent(UUID.randomUUID(), cameraId, stoppedAt);
        var metadata = KafkaEventMetadata.create(event, cameraId, tenantId, null, stoppedAt);
        var producerRecord = KafkaEventMetadata.record("stream.events", cameraId.toString(), event, metadata);
        ConsumerRecord<String, Object> record = new ConsumerRecord<>(producerRecord.topic(), 0, 7L, 0L,
                TimestampType.CREATE_TIME, -1, -1, producerRecord.key(), producerRecord.value(),
                producerRecord.headers(), java.util.Optional.empty());

        consumer.consume(record);

        verify(statuses).updateStatus(cameraId, CameraStatus.OFFLINE, null,
                KafkaEventMetadata.from(record), stoppedAt);
    }
}
