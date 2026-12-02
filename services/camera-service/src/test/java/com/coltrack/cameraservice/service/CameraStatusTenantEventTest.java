package com.coltrack.cameraservice.service;

import com.coltrack.cameraservice.entity.CameraEntity;
import com.coltrack.cameraservice.entity.CameraStatus;
import com.coltrack.cameraservice.repository.CameraRepository;
import com.coltrack.events.websocket.CameraStatusEventWs;
import com.coltrack.events.websocket.WebSocketTopics;
import org.junit.jupiter.api.Test;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.test.util.ReflectionTestUtils;
import java.util.Optional;
import java.util.UUID;
import java.time.Instant;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;

class CameraStatusTenantEventTest {
    @Test
    void metadataStatusMutationIsTransactionalForKafkaListenerPath() throws Exception {
        var method = CameraStatusService.class.getMethod("updateStatus", UUID.class, CameraStatus.class,
                String.class, com.coltrack.kafka.KafkaEventMetadata.class);

        assertNotNull(method.getAnnotation(Transactional.class));
    }

    @Test
    void streamingStatusMutationUsesPersistedCameraOwner() {
        CameraRepository cameras = mock(CameraRepository.class);
        @SuppressWarnings("unchecked") KafkaTemplate<String, Object> kafka = mock(KafkaTemplate.class);
        UUID cameraId = UUID.randomUUID(), tenantId = UUID.randomUUID();
        when(cameras.findById(cameraId)).thenReturn(Optional.of(CameraEntity.builder().id(cameraId).tenantId(tenantId).build()));
        when(cameras.updateStatus(eq(cameraId), eq(tenantId), eq(CameraStatus.ONLINE), isNull(), any())).thenReturn(1);
        CameraStatusService service = streaming(cameras, kafka);

        service.updateStatus(cameraId, CameraStatus.ONLINE, null);

        verify(cameras).updateStatus(eq(cameraId), eq(tenantId), eq(CameraStatus.ONLINE), isNull(), any());
        verify(cameras, never()).updateStatus(eq(cameraId), eq(CameraStatus.ONLINE), any(), any());
        org.mockito.ArgumentCaptor<org.apache.kafka.clients.producer.ProducerRecord<String, Object>> record =
                org.mockito.ArgumentCaptor.forClass(org.apache.kafka.clients.producer.ProducerRecord.class);
        verify(kafka).send(record.capture());
        assertEquals(WebSocketTopics.CAMERA_EVENTS, record.getValue().topic());
        assertEquals(tenantId.toString(), new String(record.getValue().headers().lastHeader("tenantId").value()));
    }

    @Test
    void streamingDoesNotMutateOrPublishStatusForUnassignedCamera() {
        CameraRepository cameras = mock(CameraRepository.class);
        @SuppressWarnings("unchecked") KafkaTemplate<String, Object> kafka = mock(KafkaTemplate.class);
        UUID cameraId = UUID.randomUUID();
        when(cameras.findById(cameraId)).thenReturn(Optional.of(CameraEntity.builder().id(cameraId).build()));

        streaming(cameras, kafka).updateStatus(cameraId, CameraStatus.ERROR, "ignored");

        verify(cameras, never()).updateStatus(any(), any(), any(), any());
        verifyNoInteractions(kafka);
    }

    @Test
    void duplicateOrOutOfOrderStreamStatusDoesNotMutateOrRepublish() {
        CameraRepository cameras = mock(CameraRepository.class);
        @SuppressWarnings("unchecked") KafkaTemplate<String, Object> kafka = mock(KafkaTemplate.class);
        UUID cameraId = UUID.randomUUID(), tenantId = UUID.randomUUID();
        Instant older = Instant.parse("2026-12-01T10:00:00Z");
        var metadata = new com.coltrack.kafka.KafkaEventMetadata(UUID.randomUUID(), "StreamStoppedEvent", 1,
                tenantId, cameraId, "stream-correlation", null, older, false);
        when(cameras.findById(cameraId)).thenReturn(Optional.of(CameraEntity.builder()
                .id(cameraId).tenantId(tenantId).build()));
        when(cameras.updateStatus(cameraId, tenantId, CameraStatus.OFFLINE, null, older)).thenReturn(0);

        streaming(cameras, kafka).updateStatus(cameraId, CameraStatus.OFFLINE, null, metadata, older);

        verify(cameras).updateStatus(cameraId, tenantId, CameraStatus.OFFLINE, null, older);
        verifyNoInteractions(kafka);
    }

    @Test
    void lateStatusAfterCameraDeletionDoesNotRecreateOrPublishCameraState() {
        CameraRepository cameras = mock(CameraRepository.class);
        @SuppressWarnings("unchecked") KafkaTemplate<String, Object> kafka = mock(KafkaTemplate.class);
        UUID cameraId = UUID.randomUUID(), tenantId = UUID.randomUUID();
        Instant eventAt = Instant.parse("2026-12-01T10:00:00Z");
        var metadata = new com.coltrack.kafka.KafkaEventMetadata(UUID.randomUUID(), "StreamStartedEvent", 1,
                tenantId, cameraId, "stream-correlation", null, eventAt, false);
        when(cameras.findById(cameraId)).thenReturn(Optional.empty());

        streaming(cameras, kafka).updateStatus(cameraId, CameraStatus.ONLINE, null, metadata, eventAt);

        verify(cameras, never()).updateStatus(any(), any(), any(), any(), any());
        verifyNoInteractions(kafka);
    }

    @Test
    void acceptedStreamStatusUsesSourceEventTimeForMonotonicUpdateAndNotification() {
        CameraRepository cameras = mock(CameraRepository.class);
        @SuppressWarnings("unchecked") KafkaTemplate<String, Object> kafka = mock(KafkaTemplate.class);
        UUID cameraId = UUID.randomUUID(), tenantId = UUID.randomUUID();
        Instant eventAt = Instant.parse("2026-12-01T10:01:00Z");
        Instant headerAt = eventAt.minusSeconds(1);
        var metadata = new com.coltrack.kafka.KafkaEventMetadata(UUID.randomUUID(), "StreamStartedEvent", 1,
                tenantId, cameraId, "stream-correlation", null, headerAt, false);
        when(cameras.findById(cameraId)).thenReturn(Optional.of(CameraEntity.builder()
                .id(cameraId).tenantId(tenantId).build()));
        when(cameras.updateStatus(cameraId, tenantId, CameraStatus.ONLINE, null, eventAt)).thenReturn(1);

        streaming(cameras, kafka).updateStatus(cameraId, CameraStatus.ONLINE, null, metadata, eventAt);

        verify(cameras).updateStatus(cameraId, tenantId, CameraStatus.ONLINE, null, eventAt);
        verify(kafka).send(any(org.apache.kafka.clients.producer.ProducerRecord.class));
    }

    private static CameraStatusService streaming(CameraRepository cameras, KafkaTemplate<String, Object> kafka) {
        CameraStatusService service = new CameraStatusService(cameras, kafka);
        ReflectionTestUtils.setField(service, "securityMode", "oidc");
        return service;
    }
}
