package com.coltrack.streamservice.controller.acceptance;

import com.coltrack.streamservice.media.IssuedMediaCredential;
import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaCredentialRecord;
import com.coltrack.streamservice.media.MediaCredentialUrls;
import com.coltrack.streamservice.media.MediaPath;
import com.coltrack.streamservice.client.MediaHlsClient;
import com.coltrack.streamservice.client.CameraClient;
import com.coltrack.streamservice.client.IngestAgentClient;
import com.coltrack.streamservice.client.dto.CameraConnectionDto;
import com.coltrack.streamservice.client.dto.CameraOwnershipDto;
import com.coltrack.streamservice.client.dto.agent.AgentOutput;
import com.coltrack.streamservice.client.dto.agent.AgentPipelineState;
import com.coltrack.streamservice.client.dto.agent.AgentPipelineStatus;
import com.coltrack.streamservice.client.dto.agent.AgentStartPipelineRequest;
import com.coltrack.streamservice.config.IngestAgentProperties;
import com.coltrack.streamservice.repository.MediaCredentialRepository;
import com.coltrack.streamservice.service.MediaCredentialCrypto;
import com.coltrack.streamservice.service.MediaCredentialService;
import com.coltrack.streamservice.service.StreamManager;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.time.Instant;
import java.net.URI;
import java.net.URISyntaxException;
import java.util.List;
import java.util.UUID;

/** Internal acceptance driver. It is absent unless both the dedicated profile and opt-in property are set. */
@RestController
@Profile("phase34-acceptance-rotation")
@ConditionalOnProperty(name = "streaming.acceptance.rotation-driver.enabled", havingValue = "true")
@RequestMapping("/internal/acceptance/rotation")
public class MediaCredentialRotationAcceptanceController {
    private static final String ACTOR = "phase34-acceptance-rotation";

    private final StreamManager streams;
    private final MediaCredentialService credentials;
    private final MediaCredentialRepository repository;
    private final MediaCredentialCrypto crypto;
    private final MediaHlsClient mediaHlsClient;
    private final CameraClient cameras;
    private final IngestAgentClient agent;
    private final IngestAgentProperties agentProperties;
    private final byte[] expectedToken;

    public MediaCredentialRotationAcceptanceController(StreamManager streams,
            MediaCredentialService credentials, MediaCredentialRepository repository,
            MediaCredentialCrypto crypto, MediaHlsClient mediaHlsClient,
            CameraClient cameras, IngestAgentClient agent, IngestAgentProperties agentProperties,
            @Value("${streaming.acceptance.rotation-driver.token:}") String token) {
        if (token == null || token.length() < 32) {
            throw new IllegalStateException("Acceptance rotation driver requires a 256-bit token");
        }
        this.streams = streams;
        this.credentials = credentials;
        this.repository = repository;
        this.crypto = crypto;
        this.mediaHlsClient = mediaHlsClient;
        this.cameras = cameras;
        this.agent = agent;
        this.agentProperties = agentProperties;
        this.expectedToken = token.getBytes(StandardCharsets.UTF_8);
    }

    @PostMapping("/prepare")
    public CredentialView prepare(@RequestHeader("X-Acceptance-Rotation-Token") String token,
            @RequestBody RotationRequest request) {
        authorize(token);
        IssuedMediaCredential prepared = credentials.prepareRotation(
                request.cameraId(), action(request.action()), ACTOR);
        return view(prepared.credentialId());
    }

    @PostMapping("/activate")
    public CredentialView activate(@RequestHeader("X-Acceptance-Rotation-Token") String token,
            @RequestBody ActivateRequest request) {
        authorize(token);
        MediaCredentialRecord record = record(request.credentialId());
        Duration overlap = request.overlapSeconds() == null ? null : Duration.ofSeconds(request.overlapSeconds());
        credentials.activate(record.credentialId(), overlap == null ? null : Instant.now().plus(overlap), ACTOR);
        return view(record.credentialId());
    }

    @PostMapping("/rotate")
    public CredentialView rotate(@RequestHeader("X-Acceptance-Rotation-Token") String token,
            @RequestBody RotationRequest request) {
        authorize(token);
        Duration overlap = request.overlapSeconds() == null ? null : Duration.ofSeconds(request.overlapSeconds());
        UUID id = streams.rotateMediaCredential(request.cameraId(), request.tenantId(),
                action(request.action()), overlap, ACTOR);
        return view(id);
    }

    @PostMapping("/rollback")
    public CredentialView rollback(@RequestHeader("X-Acceptance-Rotation-Token") String token,
            @RequestBody RollbackRequest request) {
        authorize(token);
        MediaCredentialRecord active = record(request.activeCredentialId());
        streams.rollbackMediaCredential(active.cameraId(), request.tenantId(), active.action(),
                active.credentialId(), request.previousCredentialId(), ACTOR);
        return view(request.previousCredentialId());
    }

    @PostMapping("/revoke/{credentialId}")
    public CredentialView revoke(@RequestHeader("X-Acceptance-Rotation-Token") String token,
            @PathVariable UUID credentialId) {
        authorize(token);
        credentials.revoke(credentialId, ACTOR);
        return view(credentialId);
    }

    /** Performs a real scoped HLS request through MediaMTX without returning the decrypted credential. */
    @PostMapping("/probe-read/{credentialId}")
    public CredentialProbe probeRead(@RequestHeader("X-Acceptance-Rotation-Token") String token,
            @PathVariable UUID credentialId, @RequestParam(required = false) UUID targetCameraId) {
        authorize(token);
        MediaCredentialRecord row = record(credentialId);
        UUID target = targetCameraId == null ? row.cameraId() : targetCameraId;
        CameraOwnershipDto persistedOwner = cameras.ownership(target);
        if (persistedOwner == null || !target.equals(persistedOwner.cameraId()) || persistedOwner.tenantId() == null) {
            throw new IllegalArgumentException("persisted target ownership unavailable");
        }
        CameraConnectionDto targetOwner = cameras.connection(target, persistedOwner.tenantId());
        if (targetOwner == null || !target.equals(targetOwner.id())
                || !persistedOwner.tenantId().equals(targetOwner.tenantId())) {
            throw new IllegalArgumentException("persisted target ownership unavailable");
        }
        boolean authorized = mediaHlsClient.isReady(targetOwner.tenantId(), target,
                row.credentialId().toString(), crypto.decrypt(row));
        return new CredentialProbe(row.credentialId(), row.cameraId(), target, row.action().name(),
                row.generation(), row.state().name(), authorized);
    }

    /** Replays one Camera's scoped publisher command through the real Agent and MediaMTX callback. */
    @PostMapping("/probe-publish")
    public PublishProbe probePublish(@RequestHeader("X-Acceptance-Rotation-Token") String token,
            @RequestBody PublishProbeRequest probe) {
        authorize(token);
        MediaCredentialRecord row = record(probe.credentialId());
        UUID targetCameraId = probe.targetCameraId() == null ? row.cameraId() : probe.targetCameraId();
        CameraOwnershipDto persistedOwner = cameras.ownership(targetCameraId);
        if (persistedOwner == null || !targetCameraId.equals(persistedOwner.cameraId())
                || persistedOwner.tenantId() == null) {
            throw new IllegalArgumentException("persisted Camera ownership unavailable");
        }
        CameraConnectionDto camera = cameras.connection(targetCameraId, persistedOwner.tenantId());
        if (camera == null || !targetCameraId.equals(camera.id())
                || !persistedOwner.tenantId().equals(camera.tenantId())) {
            throw new IllegalArgumentException("persisted Camera ownership unavailable");
        }
        // Never reuse a Camera-keyed Agent identity: a probe must not reconcile,
        // replace, or report readiness from a live Camera pipeline.
        UUID probeCameraId = UUID.randomUUID();
        IssuedMediaCredential publish = new IssuedMediaCredential(row.credentialId(), row.cameraId(), row.tenantId(),
                row.action(), row.generation(), row.canonicalPath(), crypto.decrypt(row));
        IssuedMediaCredential read = credentials.resolveActive(targetCameraId, MediaCredentialAction.READ);
        UUID commandId = UUID.nameUUIDFromBytes(("phase34-acceptance-probe:" + row.credentialId() + ":" + probeCameraId)
                .getBytes(StandardCharsets.UTF_8));
        String videoMode = camera.videoProcessingMode() == null ? "AUTO" : camera.videoProcessingMode().name();
        AgentStartPipelineRequest request = new AgentStartPipelineRequest(commandId, probeCameraId, camera.rtspUrl(),
                "TCP", videoMode,
                AgentOutput.rtsp(publishUrl(publish, camera.tenantId(), targetCameraId)),
                MediaCredentialUrls.forResource(agentProperties.getScopedPublishRtspBaseUrl(),
                        camera.tenantId(), targetCameraId, MediaCredentialAction.READ, read), true, true);

        try {
            AgentPipelineStatus status = agent.start(request);
            Instant deadline = Instant.now().plusSeconds(35);
            while (status != null && status.state() != AgentPipelineState.RUNNING
                    && status.state() != AgentPipelineState.FAILED && status.state() != AgentPipelineState.STOPPED
                    && !isMediaAuthenticationRejection(status)
                    && Instant.now().isBefore(deadline)) {
                try { Thread.sleep(500); }
                catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    break;
                }
                status = agent.find(probeCameraId).orElse(status);
            }
            boolean outputReady = status != null && status.state() == AgentPipelineState.RUNNING
                    && mediaHlsClient.isReady(camera.tenantId(), targetCameraId, read.credentialId().toString(), read.secret());
            String failureClass = outputReady ? "AUTHORIZED"
                    : isMediaAuthenticationRejection(status) ? "AUTH_REJECTED"
                    : status == null ? "NO_AGENT_RESULT" : status.state().name();
            return new PublishProbe(row.credentialId(), row.cameraId(), targetCameraId, row.generation(),
                    status == null ? "MISSING" : status.state().name(), failureClass, outputReady);
        } finally {
            agent.stop(probeCameraId);
        }
    }

    private static boolean isMediaAuthenticationRejection(AgentPipelineStatus status) {
        if (status == null || status.lastError() == null) return false;
        String error = status.lastError().toLowerCase(java.util.Locale.ROOT);
        return error.contains("401") || error.contains("unauthorized") || error.contains("authentication failed");
    }

    @PostMapping("/reconcile-publisher")
    public DriverAck reconcilePublisher(@RequestHeader("X-Acceptance-Rotation-Token") String token,
            @RequestBody RotationRequest request) {
        authorize(token);
        streams.reconcileMediaCredentialConsumers(request.cameraId(), request.tenantId(), MediaCredentialAction.PUBLISH);
        return new DriverAck(request.cameraId(), "RECONCILIATION_REQUESTED");
    }

    @GetMapping("/camera/{cameraId}")
    public List<CredentialView> state(@RequestHeader("X-Acceptance-Rotation-Token") String token,
            @PathVariable UUID cameraId, @RequestParam String action) {
        authorize(token);
        return repository.findScope(cameraId, action(action)).stream()
                .map(record -> new CredentialView(record.credentialId(), record.cameraId(), record.action().name(),
                        record.generation(), record.state().name(), record.retirementAt()))
                .toList();
    }

    @ExceptionHandler(RuntimeException.class)
    public ResponseEntity<DriverError> rejected(RuntimeException ignored) {
        return ResponseEntity.status(HttpStatus.CONFLICT).body(new DriverError("rotation operation rejected"));
    }

    @ExceptionHandler(ResponseStatusException.class)
    public ResponseEntity<DriverError> denied(ResponseStatusException ignored) {
        return ResponseEntity.status(HttpStatus.FORBIDDEN).body(new DriverError("acceptance driver denied"));
    }

    private void authorize(String supplied) {
        byte[] candidate = supplied == null ? new byte[0] : supplied.getBytes(StandardCharsets.UTF_8);
        if (!MessageDigest.isEqual(expectedToken, candidate)) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "acceptance driver denied");
        }
    }

    private CredentialView view(UUID id) {
        MediaCredentialRecord row = record(id);
        return new CredentialView(row.credentialId(), row.cameraId(), row.action().name(),
                row.generation(), row.state().name(), row.retirementAt());
    }

    private MediaCredentialRecord record(UUID id) {
        if (id == null) throw new IllegalArgumentException("missing credential identifier");
        return repository.find(id).orElseThrow(() -> new IllegalArgumentException("credential unavailable"));
    }

    /** Acceptance-only mismatch probe: the target path is always derived from persisted Camera ownership. */
    private String publishUrl(IssuedMediaCredential credential, UUID targetTenantId, UUID targetCameraId) {
        // This private driver deliberately tests mismatched resource/action
        // credentials. The destination is still derived from authoritative
        // persisted target ownership above, never from a caller-supplied path.
        try {
            URI base = URI.create(agentProperties.getScopedPublishRtspBaseUrl());
            if (!"rtsp".equalsIgnoreCase(base.getScheme()) || base.getHost() == null || base.getRawUserInfo() != null) {
                throw new IllegalArgumentException("Invalid MediaMTX base");
            }
            return new URI(base.getScheme(), credential.credentialId() + ":" + credential.secret(), base.getHost(),
                    base.getPort(), "/" + MediaPath.canonical(targetTenantId, targetCameraId), null, null).toASCIIString();
        } catch (URISyntaxException | RuntimeException invalid) {
            throw new IllegalArgumentException("Acceptance path substitution probe is invalid");
        }
    }

    private static MediaCredentialAction action(String value) {
        try {
            return MediaCredentialAction.valueOf(value);
        } catch (RuntimeException invalid) {
            throw new IllegalArgumentException("unsupported media action");
        }
    }

    public record RotationRequest(UUID cameraId, UUID tenantId, String action, Long overlapSeconds) { }
    public record ActivateRequest(UUID credentialId, Long overlapSeconds) { }
    public record RollbackRequest(UUID activeCredentialId, UUID previousCredentialId, UUID tenantId) { }
    public record CredentialView(UUID credentialId, UUID cameraId, String action, int generation,
                                 String state, Instant retirementAt) { }
    public record CredentialProbe(UUID credentialId, UUID cameraId, UUID requestedCameraId,
                                  String action, int generation,
                                  String lifecycleState, boolean mediaMtxAuthorized) { }
    public record PublishProbe(UUID credentialId, UUID credentialCameraId, UUID requestedCameraId, int generation,
                               String agentState, String result, boolean outputReady) { }
    public record PublishProbeRequest(UUID credentialId, UUID targetCameraId) { }
    public record DriverAck(UUID cameraId, String result) { }
    public record DriverError(String error) { }
}
