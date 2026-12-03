package com.coltrack.streamservice.service;

import com.coltrack.streamservice.client.CameraClient;
import com.coltrack.streamservice.client.dto.CameraConnectionDto;
import com.coltrack.streamservice.client.dto.CameraDto;
import com.coltrack.streamservice.client.IngestAgentClient;
import com.coltrack.streamservice.client.MediaHlsClient;
import com.coltrack.streamservice.client.dto.agent.AgentPipelineState;
import com.coltrack.streamservice.client.dto.agent.AgentPipelineStatus;
import com.coltrack.streamservice.config.IngestAgentProperties;
import com.coltrack.streamservice.config.RtspStreamProperties;
import com.coltrack.streamservice.metrics.StreamMetricsService;
import com.coltrack.streamservice.model.StreamSession;
import com.coltrack.streamservice.model.StreamConsumerLease;
import com.coltrack.streamservice.media.MediaCredentialProperties;
import com.coltrack.streamservice.media.IssuedMediaCredential;
import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaPath;
import com.coltrack.streamservice.repository.StreamConsumerLeaseRepository;
import com.coltrack.streamservice.websocket.StreamWebSocketPublisher;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.kafka.core.KafkaTemplate;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.header.Header;

import java.lang.reflect.Field;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.Executors;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class StreamManagerLeaseTest {
    private StreamConsumerLeaseRepository leases;
    private StreamManager manager;
    private KafkaTemplate<String, Object> kafka;
    private Map<UUID, StreamSession> sessions;
    private UUID cameraId;
    private StreamSession active;
    private MediaCredentialProperties mediaCredentialProperties;
    private MediaCredentialService mediaCredentialService;
    private IngestAgentClient ingestAgentClient;
    private StreamManagerOwnershipLock ownershipLock;

    @BeforeEach
    @SuppressWarnings("unchecked")
    void setUp() throws Exception {
        leases = mock(StreamConsumerLeaseRepository.class);
        kafka = mock(KafkaTemplate.class);
        mediaCredentialProperties = new MediaCredentialProperties();
        mediaCredentialService = mock(MediaCredentialService.class);
        ingestAgentClient = mock(IngestAgentClient.class);
        ownershipLock = mock(StreamManagerOwnershipLock.class);
        var ingestProperties = new IngestAgentProperties();
        ingestProperties.setEnabled(true);
        manager = new StreamManager(
                mock(CameraClient.class), mock(HlsService.class), kafka,
                mock(StreamMetricsService.class), mock(RtspStreamProperties.class),
                ingestProperties, ingestAgentClient,
                mock(MediaHlsClient.class), mock(StreamWebSocketPublisher.class), leases,
                mediaCredentialProperties, mediaCredentialService, ownershipLock);
        Field field = StreamManager.class.getDeclaredField("sessions");
        field.setAccessible(true);
        sessions = (Map<UUID, StreamSession>) field.get(manager);
        cameraId = UUID.randomUUID();
        active = StreamSession.builder().cameraId(cameraId).workerRunning(true).build();
        sessions.put(cameraId, active);
    }

    @Test
    void releasingBroadcastLeaseDoesNotStopStreamWhileLegacyConsumerRemains() {
        when(leases.hasConsumers(cameraId)).thenReturn(true);

        manager.release(cameraId, "broadcast:" + UUID.randomUUID());

        assertFalse(active.isStopRequested());
        assertSame(active, manager.find(cameraId));
    }

    @Test
    void legacyStopReleasesOnlyLegacyLease() {
        when(leases.hasConsumers(cameraId)).thenReturn(true);

        manager.stop(cameraId);

        verify(leases).release(cameraId, StreamManager.LEGACY_CONSUMER_ID);
        assertFalse(active.isStopRequested());
    }

    @Test
    void lastConsumerReleaseRequestsExactlyOneStop() {
        when(leases.hasConsumers(cameraId)).thenReturn(false);

        manager.release(cameraId, "broadcast:" + UUID.randomUUID());
        manager.release(cameraId, "broadcast:" + UUID.randomUUID());

        assertTrue(active.isStopRequested());
        assertEquals(com.coltrack.streamservice.model.StreamStatus.STOPPING, active.getStatus());
    }

    @Test
    void concurrentAcquireCallsReuseTheSameActiveSession() throws Exception {
        int count = 24;
        try (var executor = Executors.newFixedThreadPool(8)) {
            var tasks = java.util.stream.IntStream.range(0, count)
                    .mapToObj(index -> executor.submit(() -> manager.acquire(cameraId, "consumer-" + index, "TEST")))
                    .toList();
            for (var task : tasks) assertSame(active, task.get());
        }
        verify(leases, times(count)).acquire(eq(cameraId), isNull(), anyString(), eq("TEST"));
        verifyNoInteractions(findCameraClient());
        assertSame(active, sessions.get(cameraId));
    }

    @Test
    void scopedConcurrentConsumersReuseExistingPipelineWithoutCredentialOrLeaseIdentitySplit() throws Exception {
        UUID tenantId = UUID.randomUUID();
        active.setTenantId(tenantId);
        mediaCredentialProperties.setMode("scoped");
        Field mode = StreamManager.class.getDeclaredField("securityMode");
        mode.setAccessible(true);
        mode.set(manager, "oidc");

        int count = 12;
        try (var executor = Executors.newFixedThreadPool(6)) {
            var tasks = java.util.stream.IntStream.range(0, count)
                    .mapToObj(index -> executor.submit(() -> manager.acquire(cameraId, tenantId,
                            "scoped-consumer-" + index, "TEST")))
                    .toList();
            for (var task : tasks) assertSame(active, task.get());
        }

        verify(leases, times(count)).acquire(eq(cameraId), eq(tenantId), anyString(), eq("TEST"));
        verify(mediaCredentialService, never()).resolveOrCreateActive(any(), any());
        assertSame(active, manager.find(cameraId));
    }

    @Test
    void duplicateAutoStartReconciliationReusesPipelineAndStableLeaseIdentity() throws Exception {
        UUID tenantId = UUID.randomUUID();
        active.setTenantId(tenantId);
        Field mode = StreamManager.class.getDeclaredField("securityMode");
        mode.setAccessible(true);
        mode.set(manager, "oidc");
        when(findCameraClient().findById(cameraId, tenantId)).thenReturn(
                new CameraDto(cameraId, "owned", null, null, "ONLINE", null, null, true));

        manager.reconcileAutoStart(cameraId, tenantId, "camera-correlation", UUID.randomUUID());
        manager.reconcileAutoStart(cameraId, tenantId, "camera-correlation", UUID.randomUUID());

        verify(leases, times(2)).acquire(cameraId, tenantId,
                StreamManager.CAMERA_AUTO_START_CONSUMER_ID, StreamManager.CAMERA_AUTO_START_CONSUMER_TYPE);
        assertSame(active, manager.find(cameraId));
        assertTrue(sessions.size() == 1);
    }

    @Test
    void publisherRotationKeepsCameraSessionAndLeasesWhileRequestingOnlyThatPipelineStop() throws Exception {
        UUID tenantId = UUID.randomUUID();
        active.setTenantId(tenantId);
        mediaCredentialProperties.setMode("scoped");
        when(findCameraClient().connection(cameraId, tenantId)).thenReturn(
                new CameraConnectionDto(cameraId, "rtsp://camera/source",
                        com.coltrack.streamservice.model.VideoProcessingMode.AUTO, tenantId));
        var prepared = new IssuedMediaCredential(UUID.randomUUID(), cameraId, tenantId,
                MediaCredentialAction.PUBLISH, 2, MediaPath.canonical(tenantId, cameraId), "synthetic-secret");
        when(mediaCredentialService.prepareRotation(cameraId, MediaCredentialAction.PUBLISH, "operator"))
                .thenReturn(prepared);

        assertEquals(prepared.credentialId(), manager.rotateMediaCredential(cameraId, tenantId,
                MediaCredentialAction.PUBLISH, null, "operator"));

        verify(mediaCredentialService).activate(eq(prepared.credentialId()), any(), eq("operator"));
        verify(leases, never()).release(any(), anyString());
        verify(leases, never()).release(any(), any(), anyString());
        assertSame(active, manager.find(cameraId));
        assertTrue(active.isStopRequested());
    }

    @Test
    void publisherCredentialReconciliationStopsOnlyTheCameraAndPreservesItsLeaseRows() throws Exception {
        UUID tenantId = UUID.randomUUID();
        active.setTenantId(tenantId);
        mediaCredentialProperties.setMode("scoped");
        when(findCameraClient().connection(cameraId, tenantId)).thenReturn(
                new CameraConnectionDto(cameraId, "rtsp://camera/source",
                        com.coltrack.streamservice.model.VideoProcessingMode.AUTO, tenantId));

        manager.reconcileMediaCredentialConsumers(cameraId, tenantId, MediaCredentialAction.PUBLISH);

        verify(leases, never()).release(any(), anyString());
        verify(leases, never()).release(any(), any(), anyString());
        verify(leases, never()).releaseAll(any());
        verify(leases, never()).releaseAll(any(), any());
        assertSame(active, manager.find(cameraId));
        assertTrue(active.isStopRequested());
    }

    @Test
    void reconciliationStopsAgentPipelinesWithoutDesiredLeasesAndPreservesDemandedPipelines() {
        UUID orphanCamera = UUID.randomUUID();
        when(leases.findAll()).thenReturn(java.util.List.of(
                new StreamConsumerLease(cameraId, "broadcast:active", "BROADCAST", UUID.randomUUID())));
        when(ingestAgentClient.list()).thenReturn(java.util.List.of(
                agentPipeline(cameraId), agentPipeline(orphanCamera)));

        manager.reconcileLeases();

        verify(ingestAgentClient).stop(orphanCamera);
        verify(ingestAgentClient, never()).stop(cameraId);
        assertFalse(active.isStopRequested());
    }

    @Test
    void reconciliationKeepsAgentPipelineWhenAgentListingFails() {
        when(leases.findAll()).thenReturn(java.util.List.of());
        when(ingestAgentClient.list()).thenThrow(new IllegalStateException("agent unavailable"));

        assertDoesNotThrow(manager::reconcileLeases);

        verify(ingestAgentClient, never()).stop(any());
    }

    @Test
    void managerAcquiresSingletonOwnershipBeforeStartupLeaseCleanup() {
        manager.clearOrphanedLegacyLeases();

        var order = inOrder(ownershipLock, leases);
        order.verify(ownershipLock).acquire();
        order.verify(leases).releaseLegacyLeases();
    }

    @Test
    void pipelineAcquisitionFailsBeforeLeaseMutationWhenManagerOwnershipIsLost() {
        doThrow(new IllegalStateException("ownership lost")).when(ownershipLock).assertOwned();

        assertThrows(IllegalStateException.class,
                () -> manager.acquire(cameraId, "consumer", "TEST"));

        verifyNoInteractions(leases);
    }

    private AgentPipelineStatus agentPipeline(UUID id) {
        return new AgentPipelineStatus("agent", UUID.randomUUID(), id, AgentPipelineState.RUNNING,
                123L, 0, null, null, null, System.currentTimeMillis());
    }

    @Test
    void forgedTenantIsRejectedBeforeLeaseOrPipelineSideEffects() throws Exception {
        UUID callerTenant = UUID.randomUUID(), persistedTenant = UUID.randomUUID();
        sessions.clear();
        Field mode = StreamManager.class.getDeclaredField("securityMode");
        mode.setAccessible(true);
        mode.set(manager, "oidc");
        when(findCameraClient().connection(cameraId, callerTenant)).thenReturn(
                new CameraConnectionDto(cameraId, "rtsp://camera/source",
                        com.coltrack.streamservice.model.VideoProcessingMode.AUTO, persistedTenant));

        assertThrows(IllegalStateException.class,
                () -> manager.acquire(cameraId, callerTenant, "forged", "TEST"));

        verify(leases, never()).acquire(any(), any(), anyString(), anyString());
        verify(findCameraClient()).connection(cameraId, callerTenant);
        assertTrue(sessions.isEmpty());
    }

    @Test
    void lifecycleEventCarriesSessionTenantCorrelationAndCausationHeaders() {
        UUID tenantId = UUID.randomUUID(), causeId = UUID.randomUUID();
        active.setTenantId(tenantId);
        active.setCorrelationId("request-correlation");
        active.setCausationId(causeId);
        when(kafka.send(any(ProducerRecord.class))).thenReturn(java.util.concurrent.CompletableFuture.completedFuture(null));

        manager.started(active);

        org.mockito.ArgumentCaptor<ProducerRecord<String, Object>> record =
                org.mockito.ArgumentCaptor.forClass(ProducerRecord.class);
        verify(kafka).send(record.capture());
        assertEquals(tenantId.toString(), header(record.getValue(), "tenantId"));
        assertEquals("request-correlation", header(record.getValue(), "correlationId"));
        assertEquals(causeId.toString(), header(record.getValue(), "causationId"));
        assertEquals("1", header(record.getValue(), "schemaVersion"));
    }

    private static String header(ProducerRecord<?, ?> record, String name) {
        Header header = record.headers().lastHeader(name);
        return header == null ? null : new String(header.value(), java.nio.charset.StandardCharsets.UTF_8);
    }

    private CameraClient findCameraClient() throws Exception {
        Field field = StreamManager.class.getDeclaredField("cameraClient");
        field.setAccessible(true);
        return (CameraClient) field.get(manager);
    }
}
