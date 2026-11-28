package com.coltrack.websocketservice.consumer;

import com.coltrack.events.websocket.StreamEventWs;
import com.coltrack.events.websocket.WebSocketTopics;
import com.coltrack.kafka.KafkaEventMetadata;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import lombok.RequiredArgsConstructor;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.messaging.simp.SimpMessagingTemplate;
import org.springframework.stereotype.Component;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import com.coltrack.websocketservice.security.CameraTenantLookup;

@Component
@RequiredArgsConstructor
public class StreamEventListener {

    private final SimpMessagingTemplate messagingTemplate;
    private final ObjectProvider<CameraTenantLookup> tenantLookup;
    @Value("${app.security.mode:legacy}")
    private String securityMode;

    @KafkaListener(
            topics = WebSocketTopics.STREAM_EVENTS,
            groupId = "websocket-service-stream"
    )
    public void onStreamEvent(ConsumerRecord<String, StreamEventWs> record) {
        StreamEventWs event = record.value();
        KafkaEventMetadata metadata = KafkaEventMetadata.from(record);
        if (!"oidc".equalsIgnoreCase(securityMode)) {
            messagingTemplate.convertAndSend("/topic/streams", event);
            return;
        }
        if (!metadata.legacy() && (!event.cameraId().equals(metadata.resourceId())
                || !StreamEventWs.class.getSimpleName().equals(metadata.eventType()) || metadata.tenantId() == null)) {
            org.slf4j.LoggerFactory.getLogger(getClass()).warn("Drop invalid versioned stream metadata cameraId={}", event.cameraId());
            return;
        }
        tenantLookup.getObject().findAssignedTenant(event.cameraId()).ifPresentOrElse(tenantId -> {
            if (!metadata.legacy() && !tenantId.equals(metadata.tenantId())) {
                org.slf4j.LoggerFactory.getLogger(getClass()).warn("Drop stream tenant mismatch cameraId={}", event.cameraId());
                return;
            }
            messagingTemplate.convertAndSend("/topic/tenants/" + tenantId + "/streams",
                    new StreamEventWs(event.cameraId(), event.status(), null, null));
        }, () -> org.slf4j.LoggerFactory.getLogger(getClass()).warn(
                "Drop stream status event for missing or unassigned cameraId={}", event.cameraId()));
    }

    public void onStreamEvent(StreamEventWs event) {
        onStreamEvent(new ConsumerRecord<>(WebSocketTopics.STREAM_EVENTS, 0, 0L, 0L,
                org.apache.kafka.common.record.TimestampType.CREATE_TIME, -1, -1,
                event.cameraId().toString(), event, new org.apache.kafka.common.header.internals.RecordHeaders(),
                java.util.Optional.empty()));
    }
}
