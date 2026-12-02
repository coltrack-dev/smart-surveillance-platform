package com.coltrack.streamservice.consumer;

import com.coltrack.events.CameraDeletedEvent;
import com.coltrack.events.CameraRegisteredEvent;
import com.coltrack.events.CameraUpdatedEvent;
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
    void staleRegisterAndUpdateAfterDeletionCannotRecreateAutoStartLease() {
        StreamManager streams = mock(StreamManager.class);
        BroadcastService broadcasts = mock(BroadcastService.class);
        CameraClient cameras = mock(CameraClient.class);
        CameraEventsConsumer consumer = streamingConsumer(streams, broadcasts, cameras);
        UUID cameraId = UUID.randomUUID(), tenantId = UUID.randomUUID();
        Instant now = Instant.now();
        when(cameras.ownership(cameraId)).thenReturn(new CameraOwnershipDto(cameraId, tenantId, "DELETED"));

        CameraRegisteredEvent staleRegister = new CameraRegisteredEvent(cameraId, "old", "", null, true, now, tenantId);
        var registerMetadata = KafkaEventMetadata.create(staleRegister, cameraId, tenantId, null, now);
        var registerRecord = KafkaEventMetadata.record("camera.events", cameraId.toString(), staleRegister, registerMetadata);
        consumer.consume(new ConsumerRecord<>(registerRecord.topic(), 0, 8L, 0L, TimestampType.CREATE_TIME,
                -1, -1, registerRecord.key(), registerRecord.value(), registerRecord.headers(), java.util.Optional.empty()));

        CameraUpdatedEvent staleUpdate = new CameraUpdatedEvent(cameraId, "old", "", null, now, tenantId);
        var updateMetadata = KafkaEventMetadata.create(staleUpdate, cameraId, tenantId, null, now);
        var updateRecord = KafkaEventMetadata.record("camera.events", cameraId.toString(), staleUpdate, updateMetadata);
        consumer.consume(new ConsumerRecord<>(updateRecord.topic(), 0, 9L, 0L, TimestampType.CREATE_TIME,
                -1, -1, updateRecord.key(), updateRecord.value(), updateRecord.headers(), java.util.Optional.empty()));

        verify(cameras, times(2)).ownership(cameraId);
        verifyNoInteractions(streams, broadcasts);
    }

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
