package com.coltrack.streamservice.consumer;


import com.coltrack.events.CameraRegisteredEvent;
import com.coltrack.events.CameraDeletedEvent;
import com.coltrack.events.CameraUpdatedEvent;
import com.coltrack.kafka.KafkaTopics;
import com.coltrack.streamservice.client.CameraClient;
import com.coltrack.streamservice.client.dto.CameraOwnershipDto;
import com.coltrack.streamservice.service.StreamManager;
import com.coltrack.streamservice.service.BroadcastService;

import lombok.RequiredArgsConstructor;

import lombok.extern.slf4j.Slf4j;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.web.client.HttpClientErrorException;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import com.coltrack.kafka.KafkaEventMetadata;
import java.util.UUID;


@Component
@RequiredArgsConstructor
@Slf4j
public class CameraEventsConsumer {

    private final StreamManager manager;
    private final BroadcastService broadcastService;
    private final CameraClient cameraClient;
    @Value("${app.security.mode:legacy}")
    private String securityMode;

    @KafkaListener(
            topics = KafkaTopics.CAMERA_EVENTS,
            groupId = "stream-service"
    )
    public void consume(ConsumerRecord<String, Object> record) {
        process(record.value(), KafkaEventMetadata.from(record));
    }

    /** Direct legacy invocation retained for existing unit callers. */
    public void consume(Object event) {
        process(event, new KafkaEventMetadata(null, null, 0, null, null, null, null, null, true));
    }

    private void process(Object event, KafkaEventMetadata metadata) {
        Object cameraId = event instanceof CameraRegisteredEvent e ? e.cameraId()
                : event instanceof CameraDeletedEvent e ? e.cameraId()
                : event instanceof CameraUpdatedEvent e ? e.cameraId() : "unknown";
        log.info("Camera event received type={} cameraId={}", event.getClass().getSimpleName(), cameraId);
        if (!metadata.legacy() && (!metadata.resourceId().equals(cameraId)
                || !metadata.eventType().equals(event.getClass().getSimpleName()))) {
            log.warn("Ignoring camera event with inconsistent metadata cameraId={}", cameraId);
            return;
        }
        if ("oidc".equalsIgnoreCase(securityMode) && !metadata.legacy() && metadata.tenantId() == null) {
            log.warn("Ignoring versioned camera event without tenant metadata cameraId={}", cameraId);
            return;
        }
        if (event instanceof CameraRegisteredEvent registered) {
            if (registered.autoStart()) {
                if ("oidc".equalsIgnoreCase(securityMode)) {
                    CameraOwnershipDto ownership = resolveOwnership(registered.cameraId());
                    if (ownership == null || !"ACTIVE".equals(ownership.state()) || ownership.tenantId() == null
                            || claimMismatch(registered.tenantId(), metadata, ownership.tenantId())) {
                        log.warn("Ignoring auto-start for missing or unassigned camera={}", registered.cameraId());
                        return;
                    }
                    manager.acquire(registered.cameraId(), ownership.tenantId(), StreamManager.CAMERA_AUTO_START_CONSUMER_ID,
                            StreamManager.CAMERA_AUTO_START_CONSUMER_TYPE, metadata.correlationId(), metadata.eventId());
                } else {
                    manager.acquire(registered.cameraId(), registered.tenantId(), StreamManager.CAMERA_AUTO_START_CONSUMER_ID,
                            StreamManager.CAMERA_AUTO_START_CONSUMER_TYPE, metadata.correlationId(), metadata.eventId());
                }
            } else {
                log.info("Auto start disabled for camera {}", registered.cameraId());
            }
        } else if (event instanceof CameraDeletedEvent deleted) {
            if ("oidc".equalsIgnoreCase(securityMode)) {
                CameraOwnershipDto ownership = resolveOwnership(deleted.cameraId());
                if (ownership == null || !"DELETED".equals(ownership.state()) || ownership.tenantId() == null
                        || claimMismatch(deleted.tenantId(), metadata, ownership.tenantId())) {
                    log.warn("Ignoring unverified camera deletion event camera={}", deleted.cameraId());
                    return;
                }
                broadcastService.deleteForCamera(deleted.cameraId(), ownership.tenantId());
                manager.releaseAll(deleted.cameraId(), ownership.tenantId());
            } else {
                broadcastService.deleteForCamera(deleted.cameraId());
                manager.releaseAll(deleted.cameraId());
            }
        } else if (event instanceof CameraUpdatedEvent updated) {
            try {
                if ("oidc".equalsIgnoreCase(securityMode)) {
                    CameraOwnershipDto ownership = resolveOwnership(updated.cameraId());
                    if (ownership == null || !"ACTIVE".equals(ownership.state()) || ownership.tenantId() == null
                            || claimMismatch(updated.tenantId(), metadata, ownership.tenantId())) return;
                    manager.reconcileAutoStart(updated.cameraId(), ownership.tenantId(), metadata.correlationId(), metadata.eventId());
                } else {
                    manager.reconcileAutoStart(updated.cameraId(), updated.tenantId(), metadata.correlationId(), metadata.eventId());
                }
            } catch (RuntimeException error) {
                log.warn("Could not reconcile auto-start after camera update camera={}", updated.cameraId(), error);
            }
        }
    }

    private boolean claimMismatch(UUID payloadTenant, KafkaEventMetadata metadata, UUID persistedTenant) {
        return (payloadTenant != null && !payloadTenant.equals(persistedTenant))
                || (!metadata.legacy() && !persistedTenant.equals(metadata.tenantId()));
    }

    private CameraOwnershipDto resolveOwnership(java.util.UUID cameraId) {
        try {
            return cameraClient.ownership(cameraId);
        } catch (HttpClientErrorException.NotFound unknownOrNoTombstone) {
            return null;
        }
    }
}
