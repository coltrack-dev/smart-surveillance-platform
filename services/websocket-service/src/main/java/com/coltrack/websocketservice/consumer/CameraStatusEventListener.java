package com.coltrack.websocketservice.consumer;

import com.coltrack.events.websocket.CameraStatusEventWs;
import com.coltrack.events.websocket.WebSocketTopics;
import com.coltrack.kafka.KafkaEventMetadata;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import lombok.RequiredArgsConstructor;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.messaging.simp.SimpMessagingTemplate;
import org.springframework.stereotype.Component;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.beans.factory.ObjectProvider;
import com.coltrack.websocketservice.security.CameraTenantLookup;

@Component
@RequiredArgsConstructor
public class CameraStatusEventListener {

    private final SimpMessagingTemplate messagingTemplate;
    private final ObjectProvider<CameraTenantLookup> tenantLookup;
    @Value("${app.security.mode:legacy}")
    private String securityMode;

    @KafkaListener(
            topics = WebSocketTopics.CAMERA_EVENTS,
            groupId = "websocket-service-camera"
    )
    public void onCameraStatusEvent(ConsumerRecord<String, CameraStatusEventWs> record) {
        CameraStatusEventWs event = record.value();
        KafkaEventMetadata metadata = KafkaEventMetadata.from(record);
        if (!"oidc".equalsIgnoreCase(securityMode)) {
            messagingTemplate.convertAndSend("/topic/cameras/status", event);
            return;
        }
        if (!metadata.legacy() && (!event.cameraId().equals(metadata.resourceId())
                || !CameraStatusEventWs.class.getSimpleName().equals(metadata.eventType())
                || metadata.tenantId() == null)) {
            org.slf4j.LoggerFactory.getLogger(getClass()).warn("Drop invalid versioned camera status metadata cameraId={}", event.cameraId());
            return;
        }
        tenantLookup.getObject().findAssignedTenant(event.cameraId()).ifPresentOrElse(tenantId -> {
            if (!metadata.legacy() && !tenantId.equals(metadata.tenantId())) {
                org.slf4j.LoggerFactory.getLogger(getClass()).warn("Drop camera status tenant mismatch cameraId={}", event.cameraId());
                return;
            }
            messagingTemplate.convertAndSend("/topic/tenants/" + tenantId + "/cameras/status",
                    new CameraStatusEventWs(event.cameraId(), event.status(), null, event.changedAt()));
        }, () -> org.slf4j.LoggerFactory.getLogger(getClass()).warn(
                "Drop camera status event for missing or unassigned cameraId={}", event.cameraId()));
    }

    public void onCameraStatusEvent(CameraStatusEventWs event) {
        onCameraStatusEvent(new ConsumerRecord<>(WebSocketTopics.CAMERA_EVENTS, 0, 0L, 0L,
                org.apache.kafka.common.record.TimestampType.CREATE_TIME, -1, -1,
                event.cameraId().toString(), event, new org.apache.kafka.common.header.internals.RecordHeaders(),
                java.util.Optional.empty()));
    }
}
