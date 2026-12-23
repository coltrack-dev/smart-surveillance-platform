package com.coltrack.agentmanager.api;

import com.coltrack.agentmanager.service.AgentManagerService;
import com.coltrack.identity.security.TenantWorkloadJwt;
import org.springframework.http.HttpStatus;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

import java.util.UUID;

/** Scoped Stream Service workload contract; all identity fields come from the signed workload JWT. */
@RestController
@RequestMapping("/internal/v1/stream")
public class AgentMediaInternalController {
    private final AgentManagerService agents;

    public AgentMediaInternalController(AgentManagerService agents) {
        this.agents = agents;
    }

    @GetMapping("/media-assignment")
    public MediaAssignmentResponse currentMediaAssignment(@AuthenticationPrincipal Jwt jwt) {
        if (!TenantWorkloadJwt.MEDIA_ASSIGNMENT_CHECK_SCOPE.equals(jwt.getClaim(TenantWorkloadJwt.MEDIA_SCOPE_CLAIM)))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN);
        try {
            UUID tenantId = TenantWorkloadJwt.tenantId(jwt);
            UUID agentId = UUID.fromString(jwt.getClaimAsString(TenantWorkloadJwt.MEDIA_AGENT_ID_CLAIM));
            UUID cameraId = UUID.fromString(jwt.getClaimAsString(TenantWorkloadJwt.MEDIA_CAMERA_ID_CLAIM));
            long epoch = ((Number) jwt.getClaim(TenantWorkloadJwt.MEDIA_SESSION_EPOCH_CLAIM)).longValue();
            long generation = ((Number) jwt.getClaim(TenantWorkloadJwt.MEDIA_ASSIGNMENT_GENERATION_CLAIM)).longValue();
            boolean authorized = agents.isCurrentMediaAssignment(tenantId, agentId, cameraId, epoch, generation);
            return new MediaAssignmentResponse(authorized);
        } catch (RuntimeException malformed) {
            return new MediaAssignmentResponse(false);
        }
    }

    public record MediaAssignmentResponse(boolean authorized) {}
}
