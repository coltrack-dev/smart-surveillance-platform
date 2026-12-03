package com.coltrack.streamservice.worker;

import com.coltrack.streamservice.client.IngestAgentClient;
import com.coltrack.streamservice.client.MediaHlsClient;
import com.coltrack.streamservice.client.dto.agent.AgentOutput;
import com.coltrack.streamservice.client.dto.agent.AgentPipelineState;
import com.coltrack.streamservice.client.dto.agent.AgentPipelineStatus;
import com.coltrack.streamservice.client.dto.agent.AgentStartPipelineRequest;
import com.coltrack.streamservice.config.IngestAgentProperties;
import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaCredentialUrls;
import com.coltrack.streamservice.media.ScopedMediaCredentials;
import com.coltrack.streamservice.service.StreamManagerOwnershipLock;
import com.coltrack.streamservice.model.StreamSession;
import com.coltrack.streamservice.model.StreamStatus;
import com.coltrack.streamservice.model.VideoProcessingMode;
import lombok.extern.slf4j.Slf4j;
import org.springframework.web.client.HttpServerErrorException;
import org.springframework.web.client.ResourceAccessException;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.Optional;
import java.util.UUID;

/**
 * Adapts the asynchronous Rust agent lifecycle to the existing StreamListener API.
 */
@Slf4j
public class IngestAgentStreamWorker implements Runnable {

    private static final Duration MAX_RECONNECT_DELAY = Duration.ofSeconds(5);

    private final StreamSession session;
    private final IngestAgentClient client;
    private final MediaHlsClient mediaHlsClient;
    private final IngestAgentProperties properties;
    private final StreamListener listener;
    private final ScopedMediaCredentials scopedCredentials;
    private final StreamManagerOwnershipLock ownershipLock;

    public IngestAgentStreamWorker(StreamSession session, IngestAgentClient client, MediaHlsClient mediaHlsClient,
                                   IngestAgentProperties properties, StreamListener listener) {
        this(session, client, mediaHlsClient, properties, listener, null);
    }

    public IngestAgentStreamWorker(StreamSession session, IngestAgentClient client, MediaHlsClient mediaHlsClient,
                                   IngestAgentProperties properties, StreamListener listener,
                                   ScopedMediaCredentials scopedCredentials) {
        this(session, client, mediaHlsClient, properties, listener, scopedCredentials, null);
    }

    public IngestAgentStreamWorker(StreamSession session, IngestAgentClient client, MediaHlsClient mediaHlsClient,
                                   IngestAgentProperties properties, StreamListener listener,
                                   ScopedMediaCredentials scopedCredentials,
                                   StreamManagerOwnershipLock ownershipLock) {
        this.session = session;
        this.client = client;
        this.mediaHlsClient = mediaHlsClient;
        this.properties = properties;
        this.listener = listener;
        this.scopedCredentials = scopedCredentials;
        this.ownershipLock = ownershipLock;
    }

    @Override
    public void run() {
        session.setWorkerRunning(true);
        AgentPipelineState previousState = null;
        boolean stoppedPublished = false;
        boolean pipelineObserved = false;
        Duration reconnectDelay = properties.getPollInterval();
        AgentStartPipelineRequest request = startRequest();
        Instant hlsReadyDeadline = null;
        Instant nextHlsHealthCheck = Instant.MAX;
        boolean hlsReady = false;
        int consecutiveHlsFailures = 0;

        try {
            while (!session.isStopRequested()) {
                AgentPipelineStatus status;
                try {
                    if (properties.isEnabled() && ownershipLock != null) ownershipLock.assertOwned();
                    if (!pipelineObserved) {
                        // Повторяется тот же request: если POST дошёл до агента,
                        // но ответ потерялся, commandId обеспечивает идемпотентность.
                        status = client.start(request);
                    } else {
                        Optional<AgentPipelineStatus> existing =
                                client.find(session.getCameraId());
                        if (existing.isPresent()) {
                            status = existing.get();
                        } else {
                            previousState = communicationReconnecting(
                                    previousState,
                                    "Ingest agent lost pipeline state"
                            );
                            status = client.start(request);
                        }
                    }
                    pipelineObserved = true;
                    reconnectDelay = properties.getPollInterval();
                } catch (ResourceAccessException | HttpServerErrorException communicationError) {
                    previousState = communicationReconnecting(
                            previousState,
                            "Ingest agent communication failed: " + communicationError.getMessage()
                    );
                    log.warn(
                            "Waiting to reconnect to ingest agent camera={}, delay={}",
                            session.getCameraId(),
                            reconnectDelay,
                            communicationError
                    );
                    sleep(reconnectDelay);
                    reconnectDelay = nextReconnectDelay(reconnectDelay);
                    continue;
                }

                if (status.state() == AgentPipelineState.RUNNING) {
                    Instant now = Instant.now();
                    if (!hlsReady) {
                        if (hlsReadyDeadline == null) {
                            hlsReadyDeadline = now.plus(properties.getHlsReadyTimeout());
                        }
                        if (isHlsReady()) {
                            hlsReady = true;
                            consecutiveHlsFailures = 0;
                            nextHlsHealthCheck = now.plus(properties.getHlsHealthInterval());
                        } else if (!now.isBefore(hlsReadyDeadline)) {
                            previousState = communicationReconnecting(
                                    previousState,
                                    "MediaMTX HLS did not become ready"
                            );
                            client.stop(session.getCameraId());
                            pipelineObserved = false;
                            hlsReadyDeadline = null;
                            continue;
                        } else {
                            sleep(properties.getPollInterval());
                            continue;
                        }
                    } else if (!now.isBefore(nextHlsHealthCheck)) {
                        nextHlsHealthCheck = now.plus(properties.getHlsHealthInterval());
                        if (isHlsReady()) {
                            consecutiveHlsFailures = 0;
                        } else {
                            consecutiveHlsFailures++;
                            log.warn(
                                    "MediaMTX HLS health check failed camera={}, failures={}",
                                    session.getCameraId(),
                                    consecutiveHlsFailures
                            );
                            if (consecutiveHlsFailures >= properties.getHlsFailureThreshold()) {
                                previousState = communicationReconnecting(
                                        previousState,
                                        "MediaMTX HLS became unavailable"
                                );
                                client.stop(session.getCameraId());
                                pipelineObserved = false;
                                hlsReady = false;
                                hlsReadyDeadline = null;
                                consecutiveHlsFailures = 0;
                                continue;
                            }
                        }
                    }
                } else {
                    hlsReady = false;
                    hlsReadyDeadline = null;
                    nextHlsHealthCheck = Instant.MAX;
                    consecutiveHlsFailures = 0;
                }

                applyStatus(status, previousState);

                if (status.state() == AgentPipelineState.FAILED) {
                    return;
                }

                if (status.state() == AgentPipelineState.STOPPED) {
                    listener.stopped(session);
                    stoppedPublished = true;
                    return;
                }

                previousState = status.state();
                sleep(properties.getPollInterval());
            }

            client.stop(session.getCameraId());
            listener.stopped(session);
            stoppedPublished = true;
        } catch (StreamManagerOwnershipLock.OwnershipLostException ownershipLost) {
            session.setLastError("StreamManager ownership was lost");
            log.error("Stopping stream worker after ownership loss camera={}", session.getCameraId());
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            session.setLastError("Ingest agent worker was interrupted");
            listener.failed(session);
        } catch (Exception error) {
            session.setLastError("Ingest agent communication failed: " + error.getMessage());
            log.error("Ingest agent worker failed camera={}", session.getCameraId(), error);
            listener.failed(session);
        } finally {
            session.setWorkerRunning(false);
            if (session.isStopRequested() && !stoppedPublished) {
                log.warn(
                        "Stream stop was not confirmed by ingest agent camera={}",
                        session.getCameraId()
                );
            }
        }
    }

    private AgentStartPipelineRequest startRequest() {
        UUID cameraId = session.getCameraId();
        String publishUrl = properties.publishUrl(session.getTenantId(), cameraId);
        String outputProbeUrl = null;
        if (scopedCredentials != null) {
            if (session.getTenantId() == null) throw new IllegalStateException("Scoped media credential owner is missing");
            publishUrl = MediaCredentialUrls.forResource(properties.getScopedPublishRtspBaseUrl(), session.getTenantId(),
                    cameraId, MediaCredentialAction.PUBLISH, scopedCredentials.publish());
            outputProbeUrl = MediaCredentialUrls.forResource(properties.getScopedPublishRtspBaseUrl(), session.getTenantId(),
                    cameraId, MediaCredentialAction.READ, scopedCredentials.read());
        }
        return new AgentStartPipelineRequest(
                scopedCredentials == null ? UUID.randomUUID() : scopedCommandId(cameraId,
                        scopedCredentials.publish().generation()),
                cameraId,
                session.getRtspUrl(),
                "TCP",
                agentVideoMode(session.getVideoProcessingMode()),
                AgentOutput.rtsp(publishUrl),
                outputProbeUrl,
                scopedCredentials != null,
                true
        );
    }

    /** Stable, non-secret desired-state identity lets restart recovery detect a credential generation change. */
    static UUID scopedCommandId(UUID cameraId, int generation) {
        return UUID.nameUUIDFromBytes((cameraId + ":media-publish:" + generation)
                .getBytes(StandardCharsets.UTF_8));
    }

    private boolean isHlsReady() {
        if (scopedCredentials == null) return mediaHlsClient.isReady(session.getTenantId(), session.getCameraId());
        return mediaHlsClient.isReady(session.getTenantId(), session.getCameraId(),
                scopedCredentials.read().credentialId().toString(), scopedCredentials.read().secret());
    }

    static String agentVideoMode(VideoProcessingMode mode) {
        // Старые записи камеры могут не содержать videoProcessingMode.
        // Сохраняем поведение локального worker: null означает AUTO.
        if (mode == null) {
            return "AUTO";
        }
        return switch (mode) {
            case COPY -> "COPY";
            case TRANSCODE_H264 -> "H264";
            // Агент выполнит ffprobe и сам выберет COPY для H.264 либо
            // перекодирование для HEVC и неизвестного кодека.
            case AUTO -> "AUTO";
        };
    }

    private void applyStatus(AgentPipelineStatus status, AgentPipelineState previousState) {
        session.setReconnectCount(status.restartCount());
        session.setLastError(status.lastError());

        if (status.probe() != null) {
            session.setDetectedVideoCodec(status.probe().codec());
        }

        switch (status.state()) {
            case STARTING -> session.setStatus(StreamStatus.STARTING);
            case RUNNING -> {
                session.setStatus(StreamStatus.RUNNING);
                if (session.getStartedAt() == null) {
                    session.setStartedAt(Instant.now());
                }
                if (previousState != AgentPipelineState.RUNNING) {
                    listener.started(session);
                }
            }
            case RECONNECTING -> {
                session.setStatus(StreamStatus.RECONNECTING);
                if (previousState != AgentPipelineState.RECONNECTING) {
                    listener.reconnecting(session);
                }
            }
            case STOPPING -> session.setStatus(StreamStatus.STOPPING);
            case STOPPED -> session.setStatus(StreamStatus.STOPPED);
            case FAILED -> {
                session.setStatus(StreamStatus.ERROR);
                listener.failed(session);
            }
        }
    }

    private AgentPipelineState communicationReconnecting(
            AgentPipelineState previousState,
            String message
    ) {
        session.setStatus(StreamStatus.RECONNECTING);
        session.setLastError(message);
        if (previousState != AgentPipelineState.RECONNECTING) {
            listener.reconnecting(session);
        }
        return AgentPipelineState.RECONNECTING;
    }

    private Duration nextReconnectDelay(Duration current) {
        Duration doubled = current.multipliedBy(2);
        return doubled.compareTo(MAX_RECONNECT_DELAY) > 0
                ? MAX_RECONNECT_DELAY
                : doubled;
    }

    private void sleep(Duration duration) throws InterruptedException {
        Thread.sleep(duration);
    }
}
