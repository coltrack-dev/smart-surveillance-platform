package com.coltrack.streamservice.controller;

import com.coltrack.identity.security.TenantWorkloadJwt;
import com.coltrack.streamservice.client.AgentManagerMediaAuthorizationClient;
import com.coltrack.streamservice.media.IssuedMediaCredential;
import com.coltrack.streamservice.service.MediaCredentialService;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

import java.time.Instant;
import java.util.UUID;

/** Agent Manager only: scoped m2m assertions bind every operation to a verified control session. */
@RestController
@RequestMapping("/internal/v1/agent-media")
@ConditionalOnProperty(name = "app.security.mode", havingValue = "oidc")
public class AgentMediaCapabilityController {
    private final MediaCredentialService credentials;
    private final AgentManagerMediaAuthorizationClient manager;

    public AgentMediaCapabilityController(MediaCredentialService credentials,
                                          AgentManagerMediaAuthorizationClient manager) {
        this.credentials = credentials;
        this.manager = manager;
    }

    @PostMapping("/capabilities")
    public ResponseEntity<PublicationCapability> issue(@AuthenticationPrincipal Jwt jwt) {
        Identity identity = identity(jwt, TenantWorkloadJwt.MEDIA_ISSUE_SCOPE);
        requireCurrent(identity);
        return issue(identity);
    }

    @PutMapping("/capabilities")
    public ResponseEntity<PublicationCapability> renew(@AuthenticationPrincipal Jwt jwt) {
        Identity identity = identity(jwt, TenantWorkloadJwt.MEDIA_RENEW_SCOPE);
        requireCurrent(identity);
        return issue(identity);
    }

    private ResponseEntity<PublicationCapability> issue(Identity identity) {
        try {
            return capability(credentials.issueOrRenewAgentPublication(identity.tenantId(), identity.agentId(),
                    identity.cameraId(), identity.assignmentGeneration(), identity.sessionEpoch()));
        } catch (MediaCredentialService.MediaCredentialConflictException conflict) {
            return ResponseEntity.status(HttpStatus.CONFLICT).build();
        }
    }

    @DeleteMapping("/capabilities")
    public ResponseEntity<Void> revoke(@AuthenticationPrincipal Jwt jwt) {
        Identity identity = identity(jwt, TenantWorkloadJwt.MEDIA_REVOKE_SCOPE);
        credentials.revokeAgentPublication(identity.tenantId(), identity.agentId(), identity.cameraId());
        return ResponseEntity.noContent().build();
    }

    @PutMapping("/observed")
    public ResponseEntity<Void> observed(@AuthenticationPrincipal Jwt jwt, @RequestBody PublicationObservation observation) {
        Identity identity = identity(jwt, TenantWorkloadJwt.MEDIA_OBSERVED_SCOPE);
        requireCurrent(identity);
        if (observation == null || !credentials.observeAgentPublication(identity.tenantId(), identity.agentId(),
                identity.cameraId(), identity.assignmentGeneration(), identity.sessionEpoch(), observation.credentialId(),
                observation.state(), observation.mediaSessionId())) {
            throw new ResponseStatusException(HttpStatus.CONFLICT);
        }
        return ResponseEntity.noContent().build();
    }

    private void requireCurrent(Identity identity) {
        if (!manager.isCurrentAssignment(identity.tenantId(), identity.agentId(), identity.cameraId(),
                identity.sessionEpoch(), identity.assignmentGeneration())) throw new ResponseStatusException(HttpStatus.FORBIDDEN);
    }

    private static ResponseEntity<PublicationCapability> capability(java.util.Optional<MediaCredentialService.AgentPublicationGrant> result) {
        if (result.isEmpty()) return ResponseEntity.status(HttpStatus.CONFLICT).build();
        var grant = result.get();
        IssuedMediaCredential credential = grant.credential();
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(new PublicationCapability(
                credential.credentialId(), credential.credentialId().toString(), credential.secret(),
                credential.canonicalPath(), credential.generation(), grant.assignmentGeneration(),
                grant.sessionEpoch(), grant.leaseExpiresAt()));
    }

    private static Identity identity(Jwt jwt, String requiredScope) {
        if (jwt == null || !requiredScope.equals(jwt.getClaim(TenantWorkloadJwt.MEDIA_SCOPE_CLAIM)))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN);
        try {
            return new Identity(TenantWorkloadJwt.tenantId(jwt),
                    UUID.fromString(jwt.getClaimAsString(TenantWorkloadJwt.MEDIA_AGENT_ID_CLAIM)),
                    UUID.fromString(jwt.getClaimAsString(TenantWorkloadJwt.MEDIA_CAMERA_ID_CLAIM)),
                    ((Number) jwt.getClaim(TenantWorkloadJwt.MEDIA_SESSION_EPOCH_CLAIM)).longValue(),
                    ((Number) jwt.getClaim(TenantWorkloadJwt.MEDIA_ASSIGNMENT_GENERATION_CLAIM)).longValue());
        } catch (RuntimeException malformed) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN);
        }
    }

    public record PublicationCapability(UUID credentialId, String username, String password, String canonicalPath,
                                        int credentialGeneration, long assignmentGeneration, long sessionEpoch,
                                        Instant leaseExpiresAt) {
        @Override public String toString() {
            return "PublicationCapability[credentialId=" + credentialId + ", canonicalPath=" + canonicalPath
                    + ", credentialGeneration=" + credentialGeneration + ", assignmentGeneration="
                    + assignmentGeneration + ", sessionEpoch=" + sessionEpoch + ", password=<redacted>]";
        }
    }

    public record PublicationObservation(UUID credentialId, String state, String mediaSessionId) {}
    private record Identity(UUID tenantId, UUID agentId, UUID cameraId, long sessionEpoch, long assignmentGeneration) {}
}
