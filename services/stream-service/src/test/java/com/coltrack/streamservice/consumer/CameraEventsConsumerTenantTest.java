package com.coltrack.streamservice.consumer;

import com.coltrack.events.CameraDeletedEvent;
import com.coltrack.streamservice.service.BroadcastService;
import com.coltrack.streamservice.service.StreamManager;
import com.coltrack.streamservice.client.CameraClient;
import com.coltrack.streamservice.client.dto.CameraOwnershipDto;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;
import java.time.Instant;
import java.util.UUID;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.common.record.TimestampType;
import com.coltrack.kafka.KafkaEventMetadata;
import static org.mockito.Mockito.*;

class CameraEventsConsumerTenantTest {
    @Test
    void streamingIgnoresUnscopedCameraDeletionEvents() {
        StreamManager streams = mock(StreamManager.class);
        BroadcastService broadcasts = mock(BroadcastService.class);
        CameraClient cameras = mock(CameraClient.class);
        CameraEventsConsumer consumer = streamingConsumer(streams, broadcasts, cameras);
        UUID cameraId = UUID.randomUUID();

        consumer.consume(new CameraDeletedEvent(cameraId, Instant.now(), UUID.randomUUID()));

        verify(cameras).ownership(cameraId);
        verifyNoInteractions(streams, broadcasts);
    }

    @Test
    void streamingRejectsForgedCameraTenantClaim() {
        StreamManager streams = mock(StreamManager.class);
        BroadcastService broadcasts = mock(BroadcastService.class);
        CameraClient cameras = mock(CameraClient.class);
        CameraEventsConsumer consumer = streamingConsumer(streams, broadcasts, cameras);
        UUID cameraId = UUID.randomUUID(), tenantId = UUID.randomUUID(), forgedTenant = UUID.randomUUID();
        when(cameras.ownership(cameraId)).thenReturn(new CameraOwnershipDto(cameraId, tenantId, "DELETED"));

        consumer.consume(new CameraDeletedEvent(cameraId, Instant.now(), forgedTenant));

        verifyNoInteractions(streams, broadcasts);
        verify(cameras).ownership(cameraId);
    }

    @Test
    void streamingAcceptsVersionedDeletionWhenClaimMatchesPersistedOwner() {
        StreamManager streams = mock(StreamManager.class);
        BroadcastService broadcasts = mock(BroadcastService.class);
        CameraClient cameras = mock(CameraClient.class);
        CameraEventsConsumer consumer = streamingConsumer(streams, broadcasts, cameras);
        UUID cameraId = UUID.randomUUID(), tenantId = UUID.randomUUID();
        CameraDeletedEvent event = new CameraDeletedEvent(cameraId, Instant.now(), tenantId);
        when(cameras.ownership(cameraId)).thenReturn(new CameraOwnershipDto(cameraId, tenantId, "DELETED"));
        var metadata = KafkaEventMetadata.create(event, cameraId, tenantId, null, event.deletedAt(), "corr-id");
        var record = KafkaEventMetadata.record("camera.events", cameraId.toString(), event, metadata);

        consumer.consume(new ConsumerRecord<>(record.topic(), 0, 0L, 0L, TimestampType.CREATE_TIME,
                -1, -1, record.key(), record.value(), record.headers(), java.util.Optional.empty()));

        verify(broadcasts).deleteForCamera(cameraId, tenantId);
        verify(streams).releaseAll(cameraId, tenantId);
    }

    @Test
    void streamingRejectsVersionedDeletionWithoutTenantClaim() {
        StreamManager streams = mock(StreamManager.class);
        BroadcastService broadcasts = mock(BroadcastService.class);
        CameraClient cameras = mock(CameraClient.class);
        CameraEventsConsumer consumer = streamingConsumer(streams, broadcasts, cameras);
        UUID cameraId = UUID.randomUUID(), tenantId = UUID.randomUUID();
        CameraDeletedEvent event = new CameraDeletedEvent(cameraId, Instant.now(), tenantId);
        when(cameras.ownership(cameraId)).thenReturn(new CameraOwnershipDto(cameraId, tenantId, "DELETED"));
        var metadata = KafkaEventMetadata.create(event, cameraId, null, null, event.deletedAt(), "corr-id");
        var record = KafkaEventMetadata.record("camera.events", cameraId.toString(), event, metadata);

        consumer.consume(new ConsumerRecord<>(record.topic(), 0, 0L, 0L, TimestampType.CREATE_TIME,
                -1, -1, record.key(), record.value(), record.headers(), java.util.Optional.empty()));

        verify(cameras, never()).ownership(cameraId);
        verifyNoInteractions(streams, broadcasts);
    }

    private static CameraEventsConsumer streamingConsumer(StreamManager streams, BroadcastService broadcasts,
                                                           CameraClient cameras) {
        CameraEventsConsumer consumer = new CameraEventsConsumer(streams, broadcasts, cameras);
        ReflectionTestUtils.setField(consumer, "securityMode", "oidc");
        return consumer;
    }
}
