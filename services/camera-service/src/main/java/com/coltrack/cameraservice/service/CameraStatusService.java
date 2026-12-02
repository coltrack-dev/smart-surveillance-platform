package com.coltrack.cameraservice.service;

import com.coltrack.cameraservice.entity.CameraStatus;
import com.coltrack.cameraservice.entity.CameraEntity;
import com.coltrack.cameraservice.repository.CameraRepository;
import com.coltrack.events.websocket.CameraStatusEventWs;
import com.coltrack.events.websocket.WebSocketTopics;
import lombok.RequiredArgsConstructor;
import org.springframework.kafka.core.KafkaTemplate;
import com.coltrack.kafka.KafkaEventMetadata;
import org.springframework.stereotype.Service;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.UUID;


@Service
@RequiredArgsConstructor
public class CameraStatusService {

    private final CameraRepository cameraRepository;

    private final KafkaTemplate<String, Object> kafkaTemplate;
    @Value("${app.security.mode:legacy}")
    private String securityMode;

    @Transactional
    public void updateStatus(
            UUID cameraId,
            CameraStatus status,
            String reason
    ) {
        updateStatus(cameraId, status, reason, null);
    }

    @Transactional
    public void updateStatus(UUID cameraId, CameraStatus status, String reason, KafkaEventMetadata sourceMetadata) {
        updateStatus(cameraId, status, reason, sourceMetadata,
                sourceMetadata == null ? null : sourceMetadata.createdAt());
    }

    @Transactional
    public void updateStatus(UUID cameraId, CameraStatus status, String reason,
            KafkaEventMetadata sourceMetadata, Instant eventAt) {

        CameraEntity camera = cameraRepository.findById(cameraId).orElse(null);
        if (camera == null) return;
        UUID tenantId = camera.getTenantId();
        if ("oidc".equalsIgnoreCase(securityMode) && tenantId == null) return;
        if (sourceMetadata != null && !sourceMetadata.legacy()
                && (sourceMetadata.tenantId() == null || !java.util.Objects.equals(tenantId, sourceMetadata.tenantId()))) return;

        // The domain event's timestamp is the ordering watermark. Kafka headers are
        // useful fallback metadata for older payload variants, but never override it.
        Instant changedAt = eventAt != null ? eventAt
                : sourceMetadata != null && sourceMetadata.createdAt() != null
                        ? sourceMetadata.createdAt() : Instant.now();

        int changed = tenantId == null
                ? cameraRepository.updateStatus(cameraId, status, reason, changedAt)
                : cameraRepository.updateStatus(cameraId, tenantId, status, reason, changedAt);
        if (changed == 0) return;

        CameraStatusEventWs event = new CameraStatusEventWs(
                        cameraId,
                        status.name(),
                        reason,
                        changedAt
                );
        kafkaTemplate.send(KafkaEventMetadata.record(WebSocketTopics.CAMERA_EVENTS, cameraId.toString(), event,
                KafkaEventMetadata.create(event, cameraId, tenantId,
                        sourceMetadata == null ? null : sourceMetadata.eventId(), changedAt,
                        sourceMetadata == null ? null : sourceMetadata.correlationId())));
    }
}
