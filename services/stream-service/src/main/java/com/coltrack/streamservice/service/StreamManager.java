package com.coltrack.streamservice.service;

import com.coltrack.kafka.KafkaTopics;
import com.coltrack.kafka.KafkaEventMetadata;
import com.coltrack.kafka.KafkaHeaders;
import com.coltrack.streamservice.client.CameraClient;
import com.coltrack.streamservice.client.IngestAgentClient;
import com.coltrack.streamservice.client.MediaHlsClient;
import com.coltrack.streamservice.client.dto.CameraDto;
import com.coltrack.streamservice.client.dto.CameraConnectionDto;
import com.coltrack.streamservice.config.IngestAgentProperties;
import com.coltrack.streamservice.config.RtspStreamProperties;
import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaCredentialProperties;
import com.coltrack.streamservice.media.IssuedMediaCredential;
import com.coltrack.streamservice.media.ScopedMediaCredentials;
import com.coltrack.streamservice.metrics.StreamMetricsService;
import com.coltrack.streamservice.model.StreamSession;
import com.coltrack.streamservice.model.StreamStatus;
import com.coltrack.streamservice.model.StreamConsumerLease;
import com.coltrack.streamservice.repository.StreamConsumerLeaseRepository;
import com.coltrack.streamservice.websocket.StreamWebSocketPublisher;
import com.coltrack.streamservice.worker.CameraStreamWorker;
import com.coltrack.streamservice.worker.IngestAgentStreamWorker;
import com.coltrack.streamservice.worker.StreamEventPublisher;
import com.coltrack.streamservice.worker.StreamListener;
import lombok.Getter;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import jakarta.annotation.PostConstruct;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.stereotype.Service;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.beans.factory.annotation.Value;

import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.Collection;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

import com.coltrack.events.StreamStartedEvent;
import com.coltrack.events.StreamStoppedEvent;
import com.coltrack.events.StreamFailedEvent;
import com.coltrack.events.StreamReconnectingEvent;

import java.time.Instant;
import java.time.Duration;
import org.slf4j.MDC;

/**
 * Manages camera streams lifecycle.
 * Responsible for starting, stopping and tracking active streams.
 * Receives lifecycle callbacks from CameraStreamWorker through StreamListener.
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class StreamManager implements StreamListener {

    public static final String LEGACY_CONSUMER_ID = "legacy-stream-api";
    public static final String LEGACY_CONSUMER_TYPE = "LEGACY";
    public static final String CAMERA_AUTO_START_CONSUMER_ID = "camera-auto-start";
    public static final String CAMERA_AUTO_START_CONSUMER_TYPE = "CAMERA_AUTO_START";

    private final CameraClient cameraClient;
    private final HlsService hlsService;
    private final KafkaTemplate<String, Object> kafkaTemplate;
    private final StreamMetricsService metricsService;
    private final RtspStreamProperties rtspProperties;
    private final IngestAgentProperties ingestAgentProperties;
    private final IngestAgentClient ingestAgentClient;
    private final MediaHlsClient mediaHlsClient;
    //private final StreamEventPublisher streamWebSocketPublisher;
    private final StreamWebSocketPublisher streamWebSocketPublisher;
    private final StreamConsumerLeaseRepository leaseRepository;
    private final MediaCredentialProperties mediaCredentialProperties;
    private final MediaCredentialService mediaCredentialService;
    private final StreamManagerOwnershipLock ownershipLock;
    @Value("${app.security.mode:legacy}")
    private String securityMode;

    /**
     * Active camera streams.
     * Key - camera id.
     * Value - stream session.
     */
    private final Map<UUID, StreamSession> sessions = new ConcurrentHashMap<>();

    /** Discard only unowned legacy leases after a process restart; OIDC leases retain persisted tenant ownership. */
    @PostConstruct
    public void clearOrphanedLegacyLeases() {
        if (ingestAgentProperties.isEnabled()) ownershipLock.acquire();
        leaseRepository.releaseLegacyLeases();
    }


    /**
     * Starts camera stream.
     * If stream already running returns existing session.
     */
    public synchronized StreamSession start(UUID cameraId) {
        return acquire(cameraId, LEGACY_CONSUMER_ID, LEGACY_CONSUMER_TYPE);
    }

    public synchronized StreamSession start(UUID cameraId, UUID tenantId) {
        return acquire(cameraId, tenantId, LEGACY_CONSUMER_ID, LEGACY_CONSUMER_TYPE);
    }

    public synchronized StreamSession acquire(UUID cameraId, String consumerId, String consumerType) {
        return acquire(cameraId, null, consumerId, consumerType);
    }

    public synchronized StreamSession acquire(UUID cameraId, UUID tenantId, String consumerId, String consumerType) {
        return acquire(cameraId, tenantId, consumerId, consumerType, null, null);
    }

    public synchronized StreamSession acquire(UUID cameraId, UUID tenantId, String consumerId, String consumerType,
            String correlationId, UUID causationId) {
        requireManagerOwnership();
        if (correlationId == null || correlationId.isBlank()) correlationId = MDC.get(KafkaHeaders.CORRELATION_ID);
        if (mediaCredentialProperties.isScoped() && !"oidc".equalsIgnoreCase(securityMode)) {
            throw new IllegalStateException("Scoped media credentials require OIDC tenant authorization");
        }
        if (consumerId == null || consumerId.isBlank() || consumerId.length() > 160) {
            throw new IllegalArgumentException("consumerId must contain 1 to 160 characters");
        }
        if ("oidc".equalsIgnoreCase(securityMode) && tenantId == null) {
            throw new IllegalStateException("Tenant context is required for Streaming stream leases");
        }
        if ("oidc".equalsIgnoreCase(securityMode)) {
            StreamSession current = sessions.get(cameraId);
            CameraConnectionDto ownership = current == null ? cameraClient.connection(cameraId, tenantId) : null;
            UUID persistedTenant = current == null
                    ? ownership == null || !cameraId.equals(ownership.id()) ? null : ownership.tenantId()
                    : current.getTenantId();
            if (persistedTenant == null || !tenantId.equals(persistedTenant)) {
                throw new IllegalStateException("Camera ownership does not match the authorized tenant");
            }
        }
        leaseRepository.acquire(cameraId, tenantId, consumerId, consumerType);
        try {
            return ensureWorker(cameraId, tenantId, correlationId, causationId);
        } catch (RuntimeException failure) {
            leaseRepository.release(cameraId, tenantId, consumerId);
            throw failure;
        }
    }

    private StreamSession ensureWorker(UUID cameraId) {
        return ensureWorker(cameraId, null);
    }

    private StreamSession ensureWorker(UUID cameraId, UUID tenantId) {
        return ensureWorker(cameraId, tenantId, null, null);
    }

    private StreamSession ensureWorker(UUID cameraId, UUID tenantId, String correlationId, UUID causationId) {
        StreamSession existing = sessions.get(cameraId);
        if (existing != null) {
            /*
             * FFmpeg may temporarily be absent while the existing worker is
             * waiting before a reconnect. The worker flag, rather than only
             * process.isAlive(), prevents two FFmpeg processes for one camera.
             */
            if (existing.isWorkerRunning()) {
                log.info("Stream worker already owns camera={} status={} stopRequested={}",
                        cameraId, existing.getStatus(), existing.isStopRequested());
                return existing;
            }
            log.warn("Stale stream session found camera={}, removing", cameraId);
            sessions.remove(cameraId);
        }

        CameraConnectionDto camera = tenantId == null
                ? cameraClient.connection(cameraId)
                : cameraClient.connection(cameraId, tenantId);
        if (camera == null || !cameraId.equals(camera.id())) {
            throw new IllegalStateException("Camera Service returned an invalid Camera connection");
        }
        UUID persistedTenantId = camera.tenantId();
        if ("oidc".equalsIgnoreCase(securityMode)
                && (tenantId == null || persistedTenantId == null || !tenantId.equals(persistedTenantId))) {
            throw new IllegalStateException("Camera ownership does not match the authorized tenant");
        }
        if (tenantId != null && !tenantId.equals(persistedTenantId)) {
            throw new IllegalStateException("Camera ownership does not match the authorized tenant");
        }
        UUID mediaTenantId = ("oidc".equalsIgnoreCase(securityMode) || mediaCredentialProperties.isScoped())
                ? persistedTenantId : null;
        ScopedMediaCredentials resolvedScopedCredentials = null;
        if (mediaCredentialProperties.isScoped()) {
            if (!ingestAgentProperties.isEnabled() || persistedTenantId == null) {
                throw new IllegalStateException("Scoped credentials require an owned Camera and the Ingest Agent");
            }
            var publisher = mediaCredentialService.resolveOrCreateActive(cameraId, MediaCredentialAction.PUBLISH);
            var reader = mediaCredentialService.resolveOrCreateActive(cameraId, MediaCredentialAction.READ);
            if (!persistedTenantId.equals(publisher.tenantId()) || !persistedTenantId.equals(reader.tenantId())) {
                throw new IllegalStateException("Media credential ownership does not match the persisted Camera");
            }
            resolvedScopedCredentials = new ScopedMediaCredentials(publisher, reader);
        }
        final ScopedMediaCredentials scopedCredentials = resolvedScopedCredentials;
        StreamSession session = StreamSession.builder()
                .cameraId(camera.id())
                .rtspUrl(camera.rtspUrl())
                .videoProcessingMode(camera.videoProcessingMode())
                .status(StreamStatus.STARTING)
                .tenantId(("oidc".equalsIgnoreCase(securityMode) || mediaCredentialProperties.isScoped())
                        ? persistedTenantId : tenantId)
                .correlationId(correlationId)
                .causationId(causationId)
                .agentManaged(ingestAgentProperties.isEnabled())
                .build();
        if (session.isAgentManaged()) session.setHlsUrl(ingestAgentProperties.publicHlsUrl(mediaTenantId, cameraId));

        // Reserve the camera before the virtual thread starts. Otherwise a
        // concurrent second start can observe workerRunning=false in this gap.
        session.setWorkerRunning(true);
        sessions.put(cameraId, session);
        metricsService.registerSessionMetrics(session);

        log.info("Creating stream session camera={} processingMode={}", cameraId, camera.videoProcessingMode());
        Thread.startVirtualThread(() -> {
            try {
                if (session.isAgentManaged()) {
                    IngestAgentStreamWorker worker = new IngestAgentStreamWorker(
                            session, ingestAgentClient, mediaHlsClient, ingestAgentProperties, this,
                            scopedCredentials, ownershipLock);
                    log.info("Starting IngestAgentStreamWorker camera={}", cameraId);
                    worker.run();
                } else {
                    CameraStreamWorker worker = new CameraStreamWorker(session, hlsService, this, rtspProperties);
                    log.info("Starting CameraStreamWorker camera={}", cameraId);
                    worker.run();
                }
            } catch (Exception e) {
                log.error("Stream worker crashed camera={}", cameraId, e);
                failed(session);
            }
        });
        log.info("Stream worker started camera={}", cameraId);
        return session;
    }


    /**
     * Stops camera stream.
     */
    public synchronized void stop(UUID cameraId) {
        release(cameraId, LEGACY_CONSUMER_ID);
    }

    public synchronized void stop(UUID cameraId, UUID tenantId) {
        release(cameraId, tenantId, LEGACY_CONSUMER_ID);
    }

    public synchronized void release(UUID cameraId, String consumerId) {
        requireManagerOwnership();
        leaseRepository.release(cameraId, consumerId);
        if (!leaseRepository.hasConsumers(cameraId)) stopWorker(cameraId);
    }

    public synchronized void release(UUID cameraId, UUID tenantId, String consumerId) {
        requireManagerOwnership();
        leaseRepository.release(cameraId, tenantId, consumerId);
        if (!leaseRepository.hasConsumers(cameraId, tenantId) && !leaseRepository.hasConsumers(cameraId)) {
            stopWorker(cameraId);
        }
    }

    public synchronized void releaseAll(UUID cameraId) {
        requireManagerOwnership();
        leaseRepository.releaseAll(cameraId);
        stopWorker(cameraId);
    }

    public synchronized void releaseAll(UUID cameraId, UUID tenantId) {
        requireManagerOwnership();
        leaseRepository.releaseAll(cameraId, tenantId);
        if (!leaseRepository.hasConsumers(cameraId)) stopWorker(cameraId);
    }

    /** Internal operation hook: rotate one persisted Camera/action without changing leases or pipeline identity. */
    public synchronized UUID rotateMediaCredential(UUID cameraId, UUID tenantId,
            MediaCredentialAction action, Duration overlap, String actorId) {
        requireManagerOwnership();
        Duration effectiveOverlap = overlap == null ? MediaCredentialService.DEFAULT_ROTATION_OVERLAP : overlap;
        if (!mediaCredentialProperties.isScoped() || cameraId == null || tenantId == null || action == null
                || effectiveOverlap.isNegative() || effectiveOverlap.isZero()
                || effectiveOverlap.compareTo(MediaCredentialService.MAX_ROTATION_OVERLAP) > 0) {
            throw new IllegalStateException("Media credential rotation request rejected");
        }
        CameraConnectionDto owner = cameraClient.connection(cameraId, tenantId);
        if (owner == null || !cameraId.equals(owner.id()) || !tenantId.equals(owner.tenantId())) {
            throw new IllegalStateException("Camera ownership does not match the authorized tenant");
        }
        IssuedMediaCredential prepared = mediaCredentialService.prepareRotation(cameraId, action, actorId);
        mediaCredentialService.activate(prepared.credentialId(), Instant.now().plus(effectiveOverlap), actorId);
        if (action == MediaCredentialAction.PUBLISH) {
            // Keep durable consumers/leases. The current worker stops this Camera;
            // lease reconciliation starts it with the new active generation.
            stopWorker(cameraId);
        }
        log.info("Media credential generation activated camera={} action={} generation={}",
                cameraId, action, prepared.generation());
        return prepared.credentialId();
    }

    /** Internal recovery/rollback hook; a publisher is restarted only for its own Camera. */
    public synchronized void rollbackMediaCredential(UUID cameraId, UUID tenantId,
            MediaCredentialAction action, UUID activeCredentialId, UUID previousCredentialId, String actorId) {
        requireManagerOwnership();
        if (!mediaCredentialProperties.isScoped() || cameraId == null || tenantId == null) {
            throw new IllegalStateException("Media credential rollback request rejected");
        }
        CameraConnectionDto owner = cameraClient.connection(cameraId, tenantId);
        if (owner == null || !cameraId.equals(owner.id()) || !tenantId.equals(owner.tenantId())) {
            throw new IllegalStateException("Camera ownership does not match the authorized tenant");
        }
        if (!mediaCredentialService.isActive(cameraId, action, activeCredentialId)) {
            throw new IllegalStateException("Media credential scope mismatch");
        }
        mediaCredentialService.rollback(activeCredentialId, previousCredentialId, actorId);
        if (action == MediaCredentialAction.PUBLISH) stopWorker(cameraId);
        log.info("Media credential rollback completed camera={} action={}", cameraId, action);
    }

    /** Reapplies the persisted active PUBLISH generation without changing Camera leases. */
    public synchronized void reconcileMediaCredentialConsumers(UUID cameraId, UUID tenantId,
            MediaCredentialAction action) {
        requireManagerOwnership();
        if (!mediaCredentialProperties.isScoped() || cameraId == null || tenantId == null
                || action != MediaCredentialAction.PUBLISH) {
            throw new IllegalStateException("Media credential reconciliation request rejected");
        }
        CameraConnectionDto owner = cameraClient.connection(cameraId, tenantId);
        if (owner == null || !cameraId.equals(owner.id()) || !tenantId.equals(owner.tenantId())) {
            throw new IllegalStateException("Camera ownership does not match the authorized tenant");
        }
        stopWorker(cameraId);
        log.info("Media credential consumers scheduled for reconciliation camera={} action={}", cameraId, action);
    }

    public synchronized void reconcileAutoStart(UUID cameraId) {
        CameraDto camera = cameraClient.findById(cameraId);
        if (camera.autoStart()) {
            acquire(cameraId, CAMERA_AUTO_START_CONSUMER_ID, CAMERA_AUTO_START_CONSUMER_TYPE);
        } else {
            release(cameraId, CAMERA_AUTO_START_CONSUMER_ID);
        }
    }

    public synchronized void reconcileAutoStart(UUID cameraId, UUID tenantId) {
        reconcileAutoStart(cameraId, tenantId, null, null);
    }

    public synchronized void reconcileAutoStart(UUID cameraId, UUID tenantId, String correlationId, UUID causationId) {
        CameraDto camera = tenantId == null ? cameraClient.findById(cameraId) : cameraClient.findById(cameraId, tenantId);
        if (camera.autoStart()) {
            acquire(cameraId, tenantId, CAMERA_AUTO_START_CONSUMER_ID, CAMERA_AUTO_START_CONSUMER_TYPE,
                    correlationId, causationId);
        } else {
            if (tenantId == null) release(cameraId, CAMERA_AUTO_START_CONSUMER_ID);
            else release(cameraId, tenantId, CAMERA_AUTO_START_CONSUMER_ID);
        }
    }

    private void stopWorker(UUID cameraId) {
        StreamSession session = sessions.get(cameraId);
        if (session == null || session.isStopRequested()) return;
        if (!session.isWorkerRunning()) {
            sessions.remove(cameraId, session);
            return;
        }

        log.info("Manual stop requested camera={}", cameraId);

        session.setStopRequested(true);
        session.setStatus(StreamStatus.STOPPING);

        if (!session.isAgentManaged()) {
            Process process = session.getFfmpegProcess();
            if (process != null) {
                log.info("Destroying ffmpeg process camera={}", cameraId);
                process.destroyForcibly();
            }
        }
    }

    /**
     * Returns stream session by camera id.
     */
    public StreamSession find(UUID cameraId) {
        return sessions.get(cameraId);
    }

    /**
     * Returns all active streams.
     */
    public Collection<StreamSession> findAll() {
        return sessions.values();
    }

    /**
     * Removes stream session manually.
     */
    public void remove(UUID cameraId) {
        release(cameraId, LEGACY_CONSUMER_ID);
    }

    /** Restores desired consumers and stops sessions left without any owner. */
    @Scheduled(fixedDelayString = "${STREAM_LEASE_RECONCILE_INTERVAL:5000}")
    public synchronized void reconcileLeases() {
        requireManagerOwnership();
        try {
            leaseRepository.reconcileBroadcastLeases();
            Set<UUID> desiredCameras = new HashSet<>();
            for (StreamConsumerLease lease : leaseRepository.findAll()) {
                if ("oidc".equalsIgnoreCase(securityMode) && lease.tenantId() == null) continue;
                if (CAMERA_AUTO_START_CONSUMER_TYPE.equals(lease.consumerType())) {
                    try {
                        CameraDto camera = lease.tenantId() == null
                                ? cameraClient.findById(lease.cameraId())
                                : cameraClient.findById(lease.cameraId(), lease.tenantId());
                        if (!camera.autoStart()) {
                            if (lease.tenantId() == null) leaseRepository.release(lease.cameraId(), CAMERA_AUTO_START_CONSUMER_ID);
                            else leaseRepository.release(lease.cameraId(), lease.tenantId(), CAMERA_AUTO_START_CONSUMER_ID);
                            continue;
                        }
                    } catch (org.springframework.web.client.HttpClientErrorException.NotFound deletedCamera) {
                        if (lease.tenantId() == null) leaseRepository.releaseAll(lease.cameraId());
                        else leaseRepository.releaseAll(lease.cameraId(), lease.tenantId());
                        continue;
                    } catch (RuntimeException cameraServiceError) {
                        log.warn("Could not reconcile camera auto-start lease camera={}", lease.cameraId(), cameraServiceError);
                        desiredCameras.add(lease.cameraId());
                        continue;
                    }
                }
                desiredCameras.add(lease.cameraId());
                try {
                    ensureWorker(lease.cameraId(), lease.tenantId());
                } catch (RuntimeException error) {
                    log.warn("Could not reconcile stream lease camera={} consumer={}", lease.cameraId(), lease.consumerId(), error);
                }
            }
            sessions.forEach((cameraId, session) -> {
                if (!desiredCameras.contains(cameraId) && !session.isStopRequested()) stopWorker(cameraId);
            });
            if (ingestAgentProperties.isEnabled()) {
                try {
                    for (var pipeline : ingestAgentClient.list()) {
                        UUID cameraId = pipeline.cameraId();
                        if (cameraId != null && !desiredCameras.contains(cameraId)) {
                            log.info("Stopping agent pipeline without an active lease camera={}", cameraId);
                            ingestAgentClient.stop(cameraId);
                        }
                    }
                } catch (RuntimeException agentError) {
                    log.warn("Could not reconcile orphan ingest-agent pipelines; retrying later", agentError);
                }
            }
        } catch (RuntimeException databaseError) {
            log.warn("Stream lease reconciliation failed; retrying later", databaseError);
        }
    }

    private void requireManagerOwnership() {
        if (ingestAgentProperties.isEnabled()) ownershipLock.assertOwned();
    }

    /**
     * Returns available cameras from camera-service.
     */
    public Collection<CameraDto> findAvailableCameras() {
        log.debug("Loading available cameras");
        return cameraClient.findAll();
    }

    public Collection<CameraDto> findAvailableCameras(UUID tenantId) {
        return cameraClient.findAll(tenantId);
    }

    public Collection<StreamSession> findAll(UUID tenantId) {
        Set<UUID> cameraIds = new HashSet<>();
        leaseRepository.findAll(tenantId).forEach(lease -> cameraIds.add(lease.cameraId()));
        return sessions.entrySet().stream().filter(entry -> cameraIds.contains(entry.getKey()))
                .map(Map.Entry::getValue).toList();
    }

    /**
     * Called when FFmpeg started successfully.
     * CameraStreamWorker invokes this method.
     */
    @Override
    public void started(StreamSession session) {

        UUID cameraId = session.getCameraId();
        session.setStatus(StreamStatus.RUNNING);
        sessions.put(cameraId, session);

        log.info("Stream started successfully camera={}", cameraId);

        StreamStartedEvent event =
                new StreamStartedEvent(
                        UUID.randomUUID(),
                        cameraId,
                        "oidc".equalsIgnoreCase(securityMode) ? null : session.getHlsUrl(),
                        Instant.now()
                );

        publishEvent(event, session);

        streamWebSocketPublisher.onStreamStarted(event, session.getTenantId(), session.getCorrelationId());
    }


    /**
     * Called when FFmpeg stopped normally.
     */
    @Override
    public void stopped(StreamSession session) {

        UUID cameraId = session.getCameraId();
        session.setStatus(StreamStatus.STOPPED);
        sessions.remove(cameraId, session);

        log.info("Stream stopped camera={}",cameraId);

        StreamStoppedEvent event =
                new StreamStoppedEvent(
                        UUID.randomUUID(),
                        cameraId,
                        Instant.now()
                );

        publishEvent(event, session);

        streamWebSocketPublisher.onStreamStopped(event, session.getTenantId(), session.getCorrelationId());
    }


    /**
     * Called when stream failed.
     */
    @Override
    public void failed(StreamSession session) {

        UUID cameraId = session.getCameraId();
        session.setStatus(StreamStatus.ERROR);

        /*
         * Do not remove the session here. CameraStreamWorker treats most RTSP
         * failures as recoverable and continues with RECONNECTING. The session
         * is removed only when the worker has actually stopped.
         */
        log.error(
                "Stream failed camera={}, error={}",
                cameraId,
                session.getLastError()
        );

        StreamFailedEvent event =
                new StreamFailedEvent(
                        UUID.randomUUID(),
                        cameraId,
                        session.getLastError(),
                        Instant.now()
                );

        publishEvent(event, session);

        streamWebSocketPublisher.onStreamFailed(event, session.getTenantId(), session.getCorrelationId());
    }


    /**
     * Called before reconnect attempt.
     */
    @Override
    public void reconnecting(StreamSession session) {

        UUID cameraId = session.getCameraId();

        session.setStatus(
                StreamStatus.RECONNECTING
        );

        log.warn(
                "Trying to reconnect stream camera={}",
                cameraId
        );

        StreamReconnectingEvent event =
                new StreamReconnectingEvent(
                        UUID.randomUUID(),
                        cameraId,
                        Instant.now()
                );

        publishEvent(event, session);

        streamWebSocketPublisher.onStreamReconnecting(event, session.getTenantId(), session.getCorrelationId());
    }

    /**
     * Sends stream lifecycle events to Kafka.
     */
    /**
     * Sends stream lifecycle event to Kafka.
     */
    private void publishEvent(
            Object event,
            StreamSession session
    ) {
        UUID cameraId = session.getCameraId();

        log.debug(
                "Publishing stream event={} camera={}",
                event.getClass().getSimpleName(),
                cameraId
        );

        Instant createdAt = event instanceof StreamStartedEvent e ? e.startedAt()
                : event instanceof StreamStoppedEvent e ? e.stoppedAt()
                : event instanceof StreamFailedEvent e ? e.failedAt()
                : event instanceof StreamReconnectingEvent e ? e.reconnectingAt() : Instant.now();
        var metadata = KafkaEventMetadata.create(event, cameraId, session.getTenantId(), session.getCausationId(),
                createdAt, session.getCorrelationId());
        kafkaTemplate.send(KafkaEventMetadata.record(KafkaTopics.STREAM_EVENTS, cameraId.toString(), event, metadata)).whenComplete(
                (result, error) -> {

                    if (error != null) {

                        log.error(
                                "Failed publishing event={} camera={}",
                                event.getClass().getSimpleName(),
                                cameraId,
                                error
                        );

                    } else {

                        log.debug(
                                "Kafka event published event={} camera={}",
                                event.getClass().getSimpleName(),
                                cameraId
                        );
                    }
                }
        );
    }

}
