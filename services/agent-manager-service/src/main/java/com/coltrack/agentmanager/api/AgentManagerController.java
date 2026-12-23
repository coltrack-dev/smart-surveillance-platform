package com.coltrack.agentmanager.api;

import com.coltrack.agentmanager.security.AgentManagerWorkloadTokenService;
import com.coltrack.agentmanager.service.AgentManagerService;
import com.coltrack.identity.security.AuthenticatedPrincipal;
import com.coltrack.identity.security.TenantAuthorization;
import com.coltrack.identity.security.TenantContext;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

import java.net.URI;
import java.util.List;
import java.util.UUID;

@RestController
@RequestMapping("/api/v1")
public class AgentManagerController {
    private final AgentManagerService agents;
    private final TenantAuthorization authorization;

    public AgentManagerController(AgentManagerService agents, TenantAuthorization authorization) {
        this.agents = agents;
        this.authorization = authorization;
    }

    @PostMapping("/enrollments")
    public ResponseEntity<EnrollmentResponse> createEnrollment(@RequestBody CreateEnrollmentRequest request,
            @RequestHeader("X-Tenant-ID") UUID selectedTenant, @AuthenticationPrincipal Jwt jwt) {
        TenantContext tenant = authorize(jwt, selectedTenant, "agent.manage");
        var created = agents.createEnrollment(tenant.tenantId(), tenant.userId(), request.agentName());
        return ResponseEntity.created(URI.create("/api/v1/enrollments/" + created.enrollmentId()))
                .cacheControl(CacheControl.noStore()).body(new EnrollmentResponse(created.enrollmentId(), created.credential(), created.expiresAt()));
    }

    @PostMapping("/enrollments/redeem")
    public ResponseEntity<EnrollmentRedeemedResponse> redeem(@RequestBody RedeemEnrollmentRequest request) {
        var redeemed = agents.redeemEnrollment(request.credential(), request.publicKey(), request.proof());
        return ResponseEntity.status(HttpStatus.CREATED).cacheControl(CacheControl.noStore())
                .body(new EnrollmentRedeemedResponse(redeemed.agentId(), redeemed.name(), redeemed.state(),
                        redeemed.enrollmentKeyFingerprint(), "mTLS identity provisioning required"));
    }

    @GetMapping("/agents")
    public List<AgentManagerService.AgentView> list(@RequestHeader("X-Tenant-ID") UUID selectedTenant,
                                                     @AuthenticationPrincipal Jwt jwt) {
        TenantContext tenant = authorize(jwt, selectedTenant, "agent.read");
        return agents.list(tenant.tenantId());
    }

    @GetMapping("/agents/{agentId}")
    public AgentManagerService.AgentView get(@PathVariable UUID agentId, @RequestHeader("X-Tenant-ID") UUID selectedTenant,
                                              @AuthenticationPrincipal Jwt jwt) {
        TenantContext tenant = authorize(jwt, selectedTenant, "agent.read");
        return agents.get(tenant.tenantId(), agentId);
    }

    @GetMapping("/agents/{agentId}/status")
    public AgentManagerService.AgentView status(@PathVariable UUID agentId, @RequestHeader("X-Tenant-ID") UUID selectedTenant,
                                                 @AuthenticationPrincipal Jwt jwt) {
        TenantContext tenant = authorize(jwt, selectedTenant, "agent.read");
        return agents.get(tenant.tenantId(), agentId);
    }

    @GetMapping("/agents/{agentId}/desired-state")
    public List<AgentManagerService.AssignmentView> desired(@PathVariable UUID agentId,
            @RequestHeader("X-Tenant-ID") UUID selectedTenant, @AuthenticationPrincipal Jwt jwt) {
        TenantContext tenant = authorize(jwt, selectedTenant, "agent.read");
        return agents.desired(tenant.tenantId(), agentId);
    }

    @PutMapping("/agents/{agentId}/cameras/{cameraId}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void assign(@PathVariable UUID agentId, @PathVariable UUID cameraId,
            @RequestHeader("X-Tenant-ID") UUID selectedTenant, @AuthenticationPrincipal Jwt jwt) {
        TenantContext tenant = authorize(jwt, selectedTenant, "agent.manage");
        agents.assign(tenant.tenantId(), tenant.userId(), agentId, cameraId);
    }

    @DeleteMapping("/agents/{agentId}/cameras/{cameraId}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void unassign(@PathVariable UUID agentId, @PathVariable UUID cameraId,
            @RequestHeader("X-Tenant-ID") UUID selectedTenant, @AuthenticationPrincipal Jwt jwt) {
        TenantContext tenant = authorize(jwt, selectedTenant, "agent.manage");
        agents.unassign(tenant.tenantId(), tenant.userId(), agentId, cameraId);
    }

    @PutMapping("/agents/{agentId}/cameras/{cameraId}/desired-state")
    public AgentManagerService.AssignmentView desiredState(@PathVariable UUID agentId, @PathVariable UUID cameraId,
            @RequestBody DesiredStateRequest request, @RequestHeader("X-Tenant-ID") UUID selectedTenant,
            @AuthenticationPrincipal Jwt jwt) {
        TenantContext tenant = authorize(jwt, selectedTenant, "agent.manage");
        return agents.setDesiredState(tenant.tenantId(), tenant.userId(), agentId, cameraId, request.desiredState());
    }

    @PostMapping("/agents/{agentId}/disable")
    public AgentManagerService.AgentView disable(@PathVariable UUID agentId,
            @RequestHeader("X-Tenant-ID") UUID selectedTenant, @AuthenticationPrincipal Jwt jwt) {
        TenantContext tenant = authorize(jwt, selectedTenant, "agent.manage");
        return agents.lifecycle(tenant.tenantId(), tenant.userId(), agentId, "DISABLED");
    }

    @PostMapping("/agents/{agentId}/revoke")
    public AgentManagerService.AgentView revoke(@PathVariable UUID agentId,
            @RequestHeader("X-Tenant-ID") UUID selectedTenant, @AuthenticationPrincipal Jwt jwt) {
        TenantContext tenant = authorize(jwt, selectedTenant, "agent.manage");
        return agents.lifecycle(tenant.tenantId(), tenant.userId(), agentId, "REVOKED");
    }

    private TenantContext authorize(Jwt jwt, UUID selectedTenant, String permission) {
        if (jwt == null || jwt.getIssuer() == null) throw new ResponseStatusException(HttpStatus.UNAUTHORIZED);
        try {
            return authorization.require(new AuthenticatedPrincipal(jwt.getIssuer().toString(), jwt.getSubject(),
                    jwt.getClaimAsString("email"), Boolean.TRUE.equals(jwt.getClaim("email_verified")), jwt.getClaimAsString("name")),
                    selectedTenant, permission);
        } catch (TenantAuthorization.TenantMembershipRequiredException missing) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND);
        } catch (TenantAuthorization.TenantPermissionDeniedException denied) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN);
        }
    }

    @ExceptionHandler(AgentManagerService.InvalidEnrollmentException.class)
    ResponseEntity<ApiError> invalidEnrollment() { return ResponseEntity.status(HttpStatus.UNAUTHORIZED).body(new ApiError("INVALID_ENROLLMENT")); }

    @ExceptionHandler(AgentManagerService.AgentNotFoundException.class)
    ResponseEntity<ApiError> missingAgent() { return ResponseEntity.status(HttpStatus.NOT_FOUND).body(new ApiError("AGENT_NOT_FOUND")); }

    @ExceptionHandler(AgentManagerService.CameraOwnershipException.class)
    ResponseEntity<ApiError> cameraOwnership() { return ResponseEntity.status(HttpStatus.NOT_FOUND).body(new ApiError("CAMERA_NOT_AVAILABLE")); }

    @ExceptionHandler(AgentManagerService.AssignmentNotFoundException.class)
    ResponseEntity<ApiError> missingAssignment() { return ResponseEntity.status(HttpStatus.NOT_FOUND).body(new ApiError("ASSIGNMENT_NOT_FOUND")); }

    @ExceptionHandler(IllegalArgumentException.class)
    ResponseEntity<ApiError> invalidRequest() { return ResponseEntity.badRequest().body(new ApiError("INVALID_REQUEST")); }

    public record CreateEnrollmentRequest(String agentName) {}
    public record RedeemEnrollmentRequest(String credential, String publicKey, String proof) {}
    public record EnrollmentResponse(UUID enrollmentId, String credential, java.time.Instant expiresAt) {}
    public record EnrollmentRedeemedResponse(UUID agentId, String name, String state, String enrollmentKeyFingerprint, String nextStep) {}
    public record DesiredStateRequest(String desiredState) {}
    public record ApiError(String code) {}
}
