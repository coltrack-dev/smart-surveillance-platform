package com.coltrack.cameraservice.consumer;

import com.coltrack.cameraservice.entity.CameraStatus;
import com.coltrack.cameraservice.service.CameraStatusService;
import com.coltrack.events.*;

import com.coltrack.kafka.KafkaTopics;
import com.coltrack.kafka.KafkaEventMetadata;
import org.springframework.beans.factory.annotation.Value;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;

import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;


@Component
@RequiredArgsConstructor
@Slf4j
public class StreamEventConsumer {


    private final CameraStatusService cameraStatusService;


    @KafkaListener(
            topics = KafkaTopics.STREAM_EVENTS,
            groupId = "camera-service"
    )
    public void consume(ConsumerRecord<String, Object> record) {

        Object event = record.value();
        KafkaEventMetadata metadata = KafkaEventMetadata.from(record);
        Object cameraId = event instanceof StreamStartedEvent e ? e.cameraId()
                : event instanceof StreamRecoveredEvent e ? e.cameraId()
                : event instanceof StreamStoppedEvent e ? e.cameraId()
                : event instanceof StreamFailedEvent e ? e.cameraId()
                : event instanceof StreamReconnectingEvent e ? e.cameraId() : "unknown";
        log.info("Received stream event type={} cameraId={}", event.getClass().getSimpleName(), cameraId);
        if (!metadata.legacy() && (!java.util.Objects.equals(cameraId, metadata.resourceId())
                || !event.getClass().getSimpleName().equals(metadata.eventType()))) {
            log.warn("Ignoring stream event with inconsistent metadata cameraId={}", cameraId);
            return;
        }
        if ("oidc".equalsIgnoreCase(securityMode) && !metadata.legacy() && metadata.tenantId() == null) {
            log.warn("Ignoring versioned stream event without tenant metadata cameraId={}", cameraId);
            return;
        }

        if (event instanceof StreamStartedEvent e) {

            cameraStatusService.updateStatus(
                    e.cameraId(),
                    CameraStatus.ONLINE,
                    null,
                    metadata,
                    e.startedAt()
            );


        } else if (event instanceof StreamRecoveredEvent e) {

            cameraStatusService.updateStatus(
                    e.cameraId(),
                    CameraStatus.ONLINE,
                    null,
                    metadata,
                    e.recoveredAt()
            );


        } else if (event instanceof StreamStoppedEvent e) {

            cameraStatusService.updateStatus(
                    e.cameraId(),
                    CameraStatus.OFFLINE,
                    null,
                    metadata,
                    e.stoppedAt()
            );


        } else if (event instanceof StreamFailedEvent e) {

            cameraStatusService.updateStatus(
                    e.cameraId(),
                    CameraStatus.ERROR,
                    e.reason(),
                    metadata,
                    e.failedAt()
            );


        } else if (event instanceof StreamReconnectingEvent e) {

            cameraStatusService.updateStatus(
                    e.cameraId(),
                    CameraStatus.ERROR,
                    "Reconnecting",
                    metadata,
                    e.reconnectingAt()
            );


        } else {

            log.warn(
                    "Unknown stream event type: {}",
                    event.getClass()
            );
        }
    }

    @Value("${app.security.mode:legacy}")
    private String securityMode = "legacy";
}
