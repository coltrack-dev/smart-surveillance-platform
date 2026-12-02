package com.coltrack.streamservice.controller.acceptance;

import com.coltrack.streamservice.media.IssuedMediaCredential;
import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaCredentialRecord;
import com.coltrack.streamservice.media.MediaCredentialState;
import com.coltrack.streamservice.client.MediaHlsClient;
import com.coltrack.streamservice.client.CameraClient;
import com.coltrack.streamservice.client.IngestAgentClient;
import com.coltrack.streamservice.client.dto.CameraConnectionDto;
import com.coltrack.streamservice.client.dto.agent.AgentPipelineState;
import com.coltrack.streamservice.client.dto.agent.AgentPipelineStatus;
import com.coltrack.streamservice.client.dto.agent.AgentStartPipelineRequest;
import com.coltrack.streamservice.config.IngestAgentProperties;
import com.coltrack.streamservice.repository.MediaCredentialRepository;
import com.coltrack.streamservice.service.MediaCredentialCrypto;
import com.coltrack.streamservice.service.MediaCredentialService;
import com.coltrack.streamservice.service.StreamManager;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.context.annotation.AnnotatedBeanDefinitionReader;
import org.springframework.http.HttpStatus;
import org.springframework.test.context.support.TestPropertySourceUtils;
import org.springframework.web.server.ResponseStatusException;

import java.time.Instant;
import java.util.Optional;
import java.util.UUID;
import org.mockito.ArgumentCaptor;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class MediaCredentialRotationAcceptanceControllerTest {
    private static final String DRIVER_TOKEN = "synthetic-acceptance-driver-token-32-bytes";

    @Test
    void controllerIsAbsentWithoutAcceptanceProfileEvenWhenFlagIsSet() {
        try (AnnotationConfigApplicationContext context = new AnnotationConfigApplicationContext()) {
            TestPropertySourceUtils.addInlinedPropertiesToEnvironment(context,
                    "streaming.acceptance.rotation-driver.enabled=true");
            new AnnotatedBeanDefinitionReader(context).register(MediaCredentialRotationAcceptanceController.class);
            context.refresh();
            assertTrue(context.getBeansOfType(MediaCredentialRotationAcceptanceController.class).isEmpty());
        }
    }

    @Test
    void controllerIsAbsentWhenAcceptanceProfileDoesNotHaveExplicitEnableFlag() {
        try (AnnotationConfigApplicationContext context = new AnnotationConfigApplicationContext()) {
            context.getEnvironment().setActiveProfiles("phase34-acceptance-rotation");
            TestPropertySourceUtils.addInlinedPropertiesToEnvironment(context,
                    "streaming.acceptance.rotation-driver.enabled=false");
            new AnnotatedBeanDefinitionReader(context).register(MediaCredentialRotationAcceptanceController.class);
            context.refresh();
            assertTrue(context.getBeansOfType(MediaCredentialRotationAcceptanceController.class).isEmpty());
        }
    }

    @Test
    void rejectsWrongDriverTokenBeforeCallingRotationServices() {
        StreamManager streams = mock(StreamManager.class);
        MediaCredentialService credentials = mock(MediaCredentialService.class);
        MediaCredentialRepository repository = mock(MediaCredentialRepository.class);
        MediaCredentialRotationAcceptanceController controller = new MediaCredentialRotationAcceptanceController(
                streams, credentials, repository, mock(MediaCredentialCrypto.class), mock(MediaHlsClient.class),
                mock(CameraClient.class), mock(IngestAgentClient.class), new IngestAgentProperties(), DRIVER_TOKEN);

        ResponseStatusException denied = assertThrows(ResponseStatusException.class,
                () -> controller.prepare("wrong-token", new MediaCredentialRotationAcceptanceController.RotationRequest(
                        UUID.randomUUID(), UUID.randomUUID(), "PUBLISH", 120L)));

        assertEquals(HttpStatus.FORBIDDEN, denied.getStatusCode());
        verifyNoInteractions(streams, credentials, repository);
    }

    @Test
    void preparationResponseContainsOnlyNonSecretCredentialMetadata() throws Exception {
        UUID cameraId = UUID.randomUUID();
        UUID tenantId = UUID.randomUUID();
        UUID credentialId = UUID.randomUUID();
        String mediaSecret = "synthetic-media-secret-that-must-not-leak";
        IssuedMediaCredential issued = new IssuedMediaCredential(credentialId, cameraId, tenantId,
                MediaCredentialAction.PUBLISH, 2, tenantId + "/" + cameraId, mediaSecret);
        MediaCredentialRecord row = new MediaCredentialRecord(credentialId, cameraId, tenantId,
                MediaCredentialAction.PUBLISH, 2, new byte[32], new byte[12], new byte[32],
                MediaCredentialState.PREPARED, Instant.now(), "acceptance", "acceptance", null,
                null, null, null, null, null, Instant.now());
        MediaCredentialService credentials = mock(MediaCredentialService.class);
        MediaCredentialRepository repository = mock(MediaCredentialRepository.class);
        when(credentials.prepareRotation(cameraId, MediaCredentialAction.PUBLISH,
                "phase34-acceptance-rotation")).thenReturn(issued);
        when(repository.find(credentialId)).thenReturn(Optional.of(row));
        MediaCredentialRotationAcceptanceController controller = new MediaCredentialRotationAcceptanceController(
                mock(StreamManager.class), credentials, repository, mock(MediaCredentialCrypto.class),
                mock(MediaHlsClient.class), mock(CameraClient.class), mock(IngestAgentClient.class),
                new IngestAgentProperties(), DRIVER_TOKEN);

        var response = controller.prepare(DRIVER_TOKEN,
                new MediaCredentialRotationAcceptanceController.RotationRequest(cameraId, null, "PUBLISH", null));
        String serialized = new ObjectMapper().writeValueAsString(response);

        assertFalse(serialized.contains(mediaSecret));
        assertFalse(serialized.contains("secret"));
        assertTrue(serialized.contains(credentialId.toString()));
    }

    @Test
    void readProbeUsesInternalCredentialAndReturnsOnlyAuthorizationResult() throws Exception {
        UUID cameraId = UUID.randomUUID();
        UUID tenantId = UUID.randomUUID();
        UUID credentialId = UUID.randomUUID();
        MediaCredentialRecord row = new MediaCredentialRecord(credentialId, cameraId, tenantId,
                MediaCredentialAction.READ, 1, new byte[32], new byte[12], new byte[32],
                MediaCredentialState.OVERLAP, Instant.now(), "acceptance", "acceptance", Instant.now(),
                null, Instant.now().plusSeconds(120), null, null, null, Instant.now());
        MediaCredentialCrypto crypto = mock(MediaCredentialCrypto.class);
        MediaHlsClient mediaHlsClient = mock(MediaHlsClient.class);
        when(crypto.decrypt(row)).thenReturn("synthetic-read-secret");
        when(mediaHlsClient.isReady(tenantId, cameraId, credentialId.toString(), "synthetic-read-secret"))
                .thenReturn(true);
        MediaCredentialRepository repository = mock(MediaCredentialRepository.class);
        when(repository.find(credentialId)).thenReturn(Optional.of(row));
        CameraClient cameras = mock(CameraClient.class);
        when(cameras.ownership(cameraId)).thenReturn(new com.coltrack.streamservice.client.dto.CameraOwnershipDto(
                cameraId, tenantId, "ACTIVE"));
        when(cameras.connection(cameraId, tenantId)).thenReturn(new com.coltrack.streamservice.client.dto.CameraConnectionDto(
                cameraId, "rtsp://camera.test/source", com.coltrack.streamservice.model.VideoProcessingMode.AUTO, tenantId));
        MediaCredentialRotationAcceptanceController controller = new MediaCredentialRotationAcceptanceController(
                mock(StreamManager.class), mock(MediaCredentialService.class), repository, crypto, mediaHlsClient,
                cameras, mock(IngestAgentClient.class), new IngestAgentProperties(), DRIVER_TOKEN);

        var result = controller.probeRead(DRIVER_TOKEN, credentialId, null);
        String serialized = new ObjectMapper().writeValueAsString(result);

        assertTrue(result.mediaMtxAuthorized());
        assertFalse(serialized.contains("synthetic-read-secret"));
        verify(mediaHlsClient).isReady(tenantId, cameraId, credentialId.toString(), "synthetic-read-secret");
    }

    @Test
    void crossCameraPublishProbeUsesAndStopsEphemeralAgentPipeline() {
        UUID ownerCamera = UUID.randomUUID();
        UUID targetCamera = UUID.randomUUID();
        UUID ownerTenant = UUID.randomUUID();
        UUID targetTenant = UUID.randomUUID();
        UUID publishId = UUID.randomUUID();
        UUID readId = UUID.randomUUID();
        MediaCredentialRecord publishRow = new MediaCredentialRecord(publishId, ownerCamera, ownerTenant,
                MediaCredentialAction.PUBLISH, 2, new byte[32], new byte[12], new byte[32],
                MediaCredentialState.OVERLAP, Instant.now(), "acceptance", "acceptance", Instant.now(),
                null, Instant.now().plusSeconds(60), null, null, null, Instant.now());
        String publishSecret = "synthetic-publish-secret";
        MediaCredentialCrypto crypto = mock(MediaCredentialCrypto.class);
        when(crypto.decrypt(publishRow)).thenReturn(publishSecret);
        MediaCredentialRepository repository = mock(MediaCredentialRepository.class);
        when(repository.find(publishId)).thenReturn(Optional.of(publishRow));
        MediaCredentialService credentials = mock(MediaCredentialService.class);
        when(credentials.resolveActive(targetCamera, MediaCredentialAction.READ)).thenReturn(
                new IssuedMediaCredential(readId, targetCamera, targetTenant, MediaCredentialAction.READ,
                        1, targetTenant + "/" + targetCamera, "synthetic-read-secret"));
        CameraClient cameras = mock(CameraClient.class);
        when(cameras.ownership(targetCamera)).thenReturn(new com.coltrack.streamservice.client.dto.CameraOwnershipDto(
                targetCamera, targetTenant, "ACTIVE"));
        when(cameras.connection(targetCamera, targetTenant)).thenReturn(new CameraConnectionDto(targetCamera,
                "rtsp://camera-b.test/source", com.coltrack.streamservice.model.VideoProcessingMode.AUTO,
                targetTenant));
        IngestAgentClient agent = mock(IngestAgentClient.class);
        when(agent.start(any(AgentStartPipelineRequest.class))).thenAnswer(invocation -> {
            AgentStartPipelineRequest request = invocation.getArgument(0);
            return new AgentPipelineStatus("agent", request.commandId(), request.cameraId(), AgentPipelineState.RECONNECTING,
                    123L, 0, null, "rtsp://mediamtx/redacted", "ffmpeg: 401 Unauthorized", System.currentTimeMillis());
        });
        MediaCredentialRotationAcceptanceController controller = new MediaCredentialRotationAcceptanceController(
                mock(StreamManager.class), credentials, repository, crypto, mock(MediaHlsClient.class), cameras,
                agent, new IngestAgentProperties(), DRIVER_TOKEN);

        var result = controller.probePublish(DRIVER_TOKEN,
                new MediaCredentialRotationAcceptanceController.PublishProbeRequest(publishId, targetCamera));

        assertFalse(result.outputReady());
        assertEquals("AUTH_REJECTED", result.result());
        ArgumentCaptor<AgentStartPipelineRequest> captor = ArgumentCaptor.forClass(AgentStartPipelineRequest.class);
        verify(agent).start(captor.capture());
        assertNotEquals(targetCamera, captor.getValue().cameraId());
        assertTrue(captor.getValue().output().url().contains(targetTenant + "/" + targetCamera));
        assertEquals("rtsp://camera-b.test/source", captor.getValue().rtspUrl());
        verify(agent).stop(captor.getValue().cameraId());
        verify(agent, never()).stop(targetCamera);
        assertFalse(result.toString().contains(publishSecret));
    }

    @Test
    void readCredentialPublishProbeReachesMediaMtxAndReturnsOnlyDenialClassification() {
        UUID cameraId = UUID.randomUUID();
        UUID tenantId = UUID.randomUUID();
        UUID readId = UUID.randomUUID();
        MediaCredentialRecord row = new MediaCredentialRecord(readId, cameraId, tenantId,
                MediaCredentialAction.READ, 1, new byte[32], new byte[12], new byte[32],
                MediaCredentialState.ACTIVE, Instant.now(), "acceptance", "acceptance", Instant.now(),
                null, null, null, null, null, Instant.now());
        MediaCredentialCrypto crypto = mock(MediaCredentialCrypto.class);
        when(crypto.decrypt(row)).thenReturn("synthetic-read-secret");
        MediaCredentialRepository repository = mock(MediaCredentialRepository.class);
        when(repository.find(readId)).thenReturn(Optional.of(row));
        MediaCredentialService credentials = mock(MediaCredentialService.class);
        when(credentials.resolveActive(cameraId, MediaCredentialAction.READ)).thenReturn(
                new IssuedMediaCredential(readId, cameraId, tenantId, MediaCredentialAction.READ,
                        1, tenantId + "/" + cameraId, "synthetic-read-secret"));
        CameraClient cameras = mock(CameraClient.class);
        when(cameras.ownership(cameraId)).thenReturn(new com.coltrack.streamservice.client.dto.CameraOwnershipDto(
                cameraId, tenantId, "ACTIVE"));
        when(cameras.connection(cameraId, tenantId)).thenReturn(new CameraConnectionDto(cameraId,
                "rtsp://camera.test/source", com.coltrack.streamservice.model.VideoProcessingMode.COPY, tenantId));
        IngestAgentClient agent = mock(IngestAgentClient.class);
        when(agent.start(any(AgentStartPipelineRequest.class))).thenAnswer(invocation -> {
            AgentStartPipelineRequest request = invocation.getArgument(0);
            return new AgentPipelineStatus("agent", request.commandId(), request.cameraId(), AgentPipelineState.RECONNECTING,
                    123L, 0, null, "rtsp://mediamtx/redacted", "401 Unauthorized", System.currentTimeMillis());
        });
        MediaCredentialRotationAcceptanceController controller = new MediaCredentialRotationAcceptanceController(
                mock(StreamManager.class), credentials, repository, crypto, mock(MediaHlsClient.class), cameras,
                agent, new IngestAgentProperties(), DRIVER_TOKEN);

        var result = controller.probePublish(DRIVER_TOKEN,
                new MediaCredentialRotationAcceptanceController.PublishProbeRequest(readId, cameraId));

        assertEquals("AUTH_REJECTED", result.result());
        assertFalse(result.outputReady());
        ArgumentCaptor<AgentStartPipelineRequest> captor = ArgumentCaptor.forClass(AgentStartPipelineRequest.class);
        verify(agent).start(captor.capture());
        assertTrue(captor.getValue().output().url().contains("/" + tenantId + "/" + cameraId));
        verify(agent).stop(captor.getValue().cameraId());
        assertFalse(result.toString().contains("synthetic-read-secret"));
    }
}
