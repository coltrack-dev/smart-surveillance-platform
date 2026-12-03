package com.coltrack.streamservice.worker;

import com.coltrack.streamservice.client.IngestAgentClient;
import com.coltrack.streamservice.client.MediaHlsClient;
import com.coltrack.streamservice.client.dto.agent.AgentPipelineState;
import com.coltrack.streamservice.client.dto.agent.AgentPipelineStatus;
import com.coltrack.streamservice.client.dto.agent.AgentStartPipelineRequest;
import com.coltrack.streamservice.client.dto.agent.AgentStartPipelineRequest;
import com.coltrack.streamservice.config.IngestAgentProperties;
import com.coltrack.streamservice.model.StreamSession;
import com.coltrack.streamservice.model.StreamStatus;
import com.coltrack.streamservice.model.VideoProcessingMode;
import com.coltrack.streamservice.media.IssuedMediaCredential;
import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaPath;
import com.coltrack.streamservice.media.ScopedMediaCredentials;
import com.coltrack.streamservice.service.StreamManagerOwnershipLock;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.web.client.ResourceAccessException;

import java.time.Duration;
import java.util.Optional;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class IngestAgentStreamWorkerTest {

    @Test
    void scopedStartCommandCarriesSeparateCameraBoundPublishAndProbeCredentials() {
        UUID cameraId = UUID.randomUUID(), tenantId = UUID.randomUUID();
        UUID publishId = UUID.randomUUID(), readId = UUID.randomUUID();
        StreamSession session = session(cameraId);
        session.setTenantId(tenantId);
        IngestAgentClient client = mock(IngestAgentClient.class);
        AgentPipelineStatus stopped = status(AgentPipelineState.STOPPED);
        when(client.start(any())).thenReturn(stopped);
        IngestAgentProperties properties = properties();
        properties.setScopedPublishRtspBaseUrl("rtsp://mediamtx:8554");
        var publish = new IssuedMediaCredential(publishId, cameraId, tenantId, MediaCredentialAction.PUBLISH,
                1, MediaPath.canonical(tenantId, cameraId), "publish-secret");
        var read = new IssuedMediaCredential(readId, cameraId, tenantId, MediaCredentialAction.READ,
                1, MediaPath.canonical(tenantId, cameraId), "read-secret");

        new IngestAgentStreamWorker(session, client, mock(MediaHlsClient.class), properties,
                mock(StreamListener.class), new ScopedMediaCredentials(publish, read)).run();

        ArgumentCaptor<AgentStartPipelineRequest> captor = ArgumentCaptor.forClass(AgentStartPipelineRequest.class);
        verify(client).start(captor.capture());
        var command = captor.getValue();
        assertTrue(command.output().url().startsWith("rtsp://" + publishId + ":publish-secret@mediamtx:8554/"));
        assertTrue(command.outputProbeUrl().startsWith("rtsp://" + readId + ":read-secret@mediamtx:8554/"));
        assertTrue(command.output().url().endsWith("/" + tenantId + "/" + cameraId));
        assertTrue(command.outputProbeUrl().endsWith("/" + tenantId + "/" + cameraId));
        assertTrue(command.requireOutputProbeCredentials());
        assertEquals(IngestAgentStreamWorker.scopedCommandId(cameraId, 1), command.commandId());
        assertNotEquals(IngestAgentStreamWorker.scopedCommandId(cameraId, 1),
                IngestAgentStreamWorker.scopedCommandId(cameraId, 2));
        assertFalse(command.toString().contains("publish-secret"));
        assertFalse(command.toString().contains("read-secret"));
    }

    @Test
    void publishesToCanonicalPathDerivedFromPersistedTenant() {
        UUID cameraId = UUID.randomUUID(), tenantId = UUID.randomUUID();
        StreamSession session = session(cameraId);
        session.setTenantId(tenantId);
        IngestAgentClient client = mock(IngestAgentClient.class);
        AgentPipelineStatus stopped = status(AgentPipelineState.STOPPED);
        when(client.start(any())).thenReturn(stopped);
        IngestAgentProperties properties = properties();
        properties.setPublishRtspBaseUrl("rtsp://mediamtx:8554");

        new IngestAgentStreamWorker(session, client, mock(MediaHlsClient.class), properties,
                mock(StreamListener.class)).run();

        ArgumentCaptor<AgentStartPipelineRequest> request = ArgumentCaptor.forClass(AgentStartPipelineRequest.class);
        verify(client).start(request.capture());
        assertEquals("rtsp://mediamtx:8554/" + tenantId + "/" + cameraId,
                request.getValue().output().url());
    }

    @Test
    void mapsExistingVideoModesToAgentContract() {
        assertEquals(
                "COPY",
                IngestAgentStreamWorker.agentVideoMode(VideoProcessingMode.COPY)
        );
        assertEquals(
                "H264",
                IngestAgentStreamWorker.agentVideoMode(VideoProcessingMode.TRANSCODE_H264)
        );
        assertEquals(
                "AUTO",
                IngestAgentStreamWorker.agentVideoMode(VideoProcessingMode.AUTO)
        );
        assertEquals("AUTO", IngestAgentStreamWorker.agentVideoMode(null));
    }

    @Test
    void recreatesMissingPipelineWithTheSameCommandId() {
        UUID cameraId = UUID.randomUUID();
        StreamSession session = session(cameraId);
        IngestAgentClient client = mock(IngestAgentClient.class);
        MediaHlsClient mediaHlsClient = readyHlsClient(cameraId);
        StreamListener listener = mock(StreamListener.class);
        IngestAgentProperties properties = properties();
        AgentPipelineStatus starting = status(AgentPipelineState.STARTING);
        AgentPipelineStatus running = status(AgentPipelineState.RUNNING);
        AgentPipelineStatus stopped = status(AgentPipelineState.STOPPED);

        when(client.find(cameraId)).thenReturn(
                Optional.of(running),
                Optional.empty(),
                Optional.of(stopped)
        );
        when(client.start(any())).thenReturn(starting);

        new IngestAgentStreamWorker(
                session, client, mediaHlsClient, properties, listener
        ).run();

        ArgumentCaptor<AgentStartPipelineRequest> requests =
                ArgumentCaptor.forClass(AgentStartPipelineRequest.class);
        verify(client, times(2)).start(requests.capture());
        assertEquals(
                requests.getAllValues().get(0).commandId(),
                requests.getAllValues().get(1).commandId()
        );
        verify(listener).reconnecting(session);
        verify(listener).started(session);
        verify(listener).stopped(session);
    }

    @Test
    void retriesAfterTemporaryAgentCommunicationFailure() {
        UUID cameraId = UUID.randomUUID();
        StreamSession session = session(cameraId);
        IngestAgentClient client = mock(IngestAgentClient.class);
        MediaHlsClient mediaHlsClient = readyHlsClient(cameraId);
        StreamListener listener = mock(StreamListener.class);
        IngestAgentProperties properties = properties();
        AgentPipelineStatus starting = status(AgentPipelineState.STARTING);
        AgentPipelineStatus running = status(AgentPipelineState.RUNNING);
        AgentPipelineStatus stopped = status(AgentPipelineState.STOPPED);

        when(client.find(cameraId))
                .thenThrow(new ResourceAccessException("connection refused"))
                .thenReturn(Optional.of(running))
                .thenReturn(Optional.of(stopped));
        when(client.start(any())).thenReturn(starting);

        new IngestAgentStreamWorker(
                session, client, mediaHlsClient, properties, listener
        ).run();

        verify(client, times(3)).find(cameraId);
        verify(client).start(any());
        verify(listener).reconnecting(session);
        verify(listener).started(session);
        verify(listener).stopped(session);
    }

    @Test
    void doesNotPublishRunningBeforeHlsIsReady() {
        UUID cameraId = UUID.randomUUID();
        StreamSession session = session(cameraId);
        IngestAgentClient client = mock(IngestAgentClient.class);
        MediaHlsClient mediaHlsClient = mock(MediaHlsClient.class);
        StreamListener listener = mock(StreamListener.class);
        IngestAgentProperties properties = properties();
        AgentPipelineStatus starting = status(AgentPipelineState.STARTING);
        AgentPipelineStatus running = status(AgentPipelineState.RUNNING);
        AgentPipelineStatus stopped = status(AgentPipelineState.STOPPED);

        when(client.start(any())).thenReturn(starting);
        when(client.find(cameraId)).thenReturn(
                Optional.of(running),
                Optional.of(running),
                Optional.of(stopped)
        );
        when(mediaHlsClient.isReady(null, cameraId)).thenReturn(false, true);

        new IngestAgentStreamWorker(
                session, client, mediaHlsClient, properties, listener
        ).run();

        verify(mediaHlsClient, times(2)).isReady(null, cameraId);
        verify(listener, times(1)).started(session);
        verify(listener).stopped(session);
    }

    @Test
    void lostManagerOwnershipStopsBeforeAnyAgentCommand() {
        UUID cameraId = UUID.randomUUID();
        StreamSession session = session(cameraId);
        IngestAgentClient client = mock(IngestAgentClient.class);
        IngestAgentProperties properties = properties();
        properties.setEnabled(true);
        StreamManagerOwnershipLock ownershipLock = mock(StreamManagerOwnershipLock.class);
        doThrow(new StreamManagerOwnershipLock.OwnershipLostException("ownership lost"))
                .when(ownershipLock).assertOwned();

        StreamListener listener = mock(StreamListener.class);
        assertDoesNotThrow(() -> new IngestAgentStreamWorker(
                session, client, mock(MediaHlsClient.class), properties, listener, null, ownershipLock).run());

        verify(client, never()).start(any());
        verify(client, never()).find(any());
        verify(listener, never()).failed(session);
    }

    private StreamSession session(UUID cameraId) {
        return StreamSession.builder()
                .cameraId(cameraId)
                .rtspUrl("rtsp://camera.test/live")
                .videoProcessingMode(VideoProcessingMode.AUTO)
                .status(StreamStatus.STARTING)
                .build();
    }

    private IngestAgentProperties properties() {
        IngestAgentProperties properties = new IngestAgentProperties();
        properties.setPollInterval(Duration.ZERO);
        properties.setPublishRtspBaseUrl("rtsp://mediamtx:8554");
        properties.setHlsReadyTimeout(Duration.ofSeconds(1));
        properties.setHlsHealthInterval(Duration.ofDays(1));
        return properties;
    }

    private MediaHlsClient readyHlsClient(UUID cameraId) {
        MediaHlsClient client = mock(MediaHlsClient.class);
        when(client.isReady(null, cameraId)).thenReturn(true);
        return client;
    }

    private AgentPipelineStatus status(AgentPipelineState state) {
        AgentPipelineStatus status = mock(AgentPipelineStatus.class);
        when(status.state()).thenReturn(state);
        return status;
    }
}
