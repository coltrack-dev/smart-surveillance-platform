package com.coltrack.agentmanager.api;

import com.coltrack.agentmanager.security.AgentCertificateIssuer;
import com.coltrack.agentmanager.service.AgentCertificateService;
import com.coltrack.agentmanager.control.AgentControlConnectionRegistry;
import com.coltrack.agentmanager.service.AgentManagerService;
import com.coltrack.agentmanager.service.EnrollmentRateLimiter;
import com.coltrack.agentmanager.client.StreamMediaCapabilityClient;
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
import org.springframework.beans.factory.annotation.Autowired;
import jakarta.servlet.http.HttpServletRequest;

import java.net.URI;
import java.util.List;
import java.util.UUID;

@RestController
@RequestMapping("/api/v1")
public class AgentManagerController {
    private final AgentManagerService agents;
    private final AgentCertificateService certificates;
    private final AgentControlConnectionRegistry connections;
    private final TenantAuthorization authorization;
    private final StreamMediaCapabilityClient media;

    public AgentManagerController(AgentManagerService agents, AgentCertificateService certificates,
                                  AgentControlConnectionRegistry connections, TenantAuthorization authorization) {
        this(agents, certificates, connections, authorization, null);
    }

    @Autowired
    public AgentManagerController(AgentManagerService agents, AgentCertificateService certificates,
                                  AgentControlConnectionRegistry connections, TenantAuthorization authorization,
                                  StreamMediaCapabilityClient media) {
        this.agents = agents;
        this.certificates = certificates;
        this.connections = connections;
        this.authorization = authorization;
        this.media = media;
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
    public ResponseEntity<EnrollmentRedeemedResponse> redeem(@RequestBody RedeemEnrollmentRequest request, HttpServletRequest servletRequest) {
        var redeemed = agents.redeemEnrollment(request.credential(), request.publicKey(), request.proof(), servletRequest.getRemoteAddr());
        AgentCertificateIssuer.IssuedCertificate certificate = redeemed.certificate();
        return ResponseEntity.status(HttpStatus.CREATED).cacheControl(CacheControl.noStore())
                .body(new EnrollmentRedeemedResponse(redeemed.agentId(), redeemed.name(), redeemed.state(),
                        redeemed.enrollmentKeyFingerprint(), certificate.certificatePem(), certificate.serialNumber(),
                        certificate.fingerprint(), certificate.expiresAt()));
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
        revokeMedia(agents.mediaAssignmentSnapshot(tenant.tenantId(), agentId, cameraId));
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
        AgentManagerService.AgentView disabled = agents.lifecycle(tenant.tenantId(), tenant.userId(), agentId, "DISABLED");
        revokeAgentMedia(tenant.tenantId(), agentId);
        connections.disconnect(agentId, "Agent disabled");
        return disabled;
    }

    @PostMapping("/agents/{agentId}/revoke")
    public AgentManagerService.AgentView revoke(@PathVariable UUID agentId,
            @RequestHeader("X-Tenant-ID") UUID selectedTenant, @AuthenticationPrincipal Jwt jwt) {
        TenantContext tenant = authorize(jwt, selectedTenant, "agent.manage");
        AgentManagerService.AgentView revoked = agents.lifecycle(tenant.tenantId(), tenant.userId(), agentId, "REVOKED");
        revokeAgentMedia(tenant.tenantId(), agentId);
        connections.disconnect(agentId, "Agent revoked");
        return revoked;
    }

    @PostMapping("/agents/{agentId}/certificates/rotate")
    public CertificateResponse rotateCertificate(@PathVariable UUID agentId, @RequestBody RotateCertificateRequest request,
            @RequestHeader("X-Tenant-ID") UUID selectedTenant, @AuthenticationPrincipal Jwt jwt) {
        TenantContext tenant = authorize(jwt, selectedTenant, "agent.manage");
        var result = certificates.rotate(tenant.tenantId(), agentId, request.publicKey(), request.proof(), tenant.userId());
        connections.disconnect(agentId, "Agent certificate rotated");
        AgentCertificateIssuer.IssuedCertificate certificate = result.certificate();
        return new CertificateResponse(result.agentId(), certificate.certificatePem(), certificate.serialNumber(),
                certificate.fingerprint(), certificate.expiresAt());
    }

    @PostMapping("/agents/{agentId}/certificates/{serialNumber}/revoke")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void revokeCertificate(@PathVariable UUID agentId, @PathVariable String serialNumber,
            @RequestHeader("X-Tenant-ID") UUID selectedTenant, @AuthenticationPrincipal Jwt jwt) {
        TenantContext tenant = authorize(jwt, selectedTenant, "agent.manage");
        certificates.revoke(tenant.tenantId(), agentId, serialNumber, "ADMIN_REVOKED", tenant.userId());
        connections.disconnect(agentId, "Agent certificate revoked");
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

    private void revokeAgentMedia(UUID tenantId, UUID agentId) {
        if (media == null) return;
        for (AgentManagerService.ControlAssignment assignment : agents.controlSnapshot(tenantId, agentId)) {
            try { revokeMedia(agents.mediaAssignmentSnapshot(tenantId, agentId, assignment.cameraId())); }
            catch (RuntimeException unavailable) { /* Stream Service's durable reconciler will enforce the new epoch. */ }
        }
    }

    private void revokeMedia(AgentManagerService.MediaAssignmentSnapshot assignment) {
        if (media == null) return;
        try {
            media.revoke(assignment.tenantId(), assignment.agentId(), assignment.cameraId(),
                    assignment.sessionEpoch(), assignment.assignmentGeneration());
        } catch (RuntimeException unavailable) {
            // Manager DB state is authoritative; Stream Service also polls it and fences sessions.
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

    @ExceptionHandler(AgentCertificateService.InvalidCertificateException.class)
    ResponseEntity<ApiError> invalidCertificate() { return ResponseEntity.status(HttpStatus.NOT_FOUND).body(new ApiError("CERTIFICATE_NOT_AVAILABLE")); }

    @ExceptionHandler(EnrollmentRateLimiter.RateLimitExceededException.class)
    ResponseEntity<ApiError> rateLimited() { return ResponseEntity.status(HttpStatus.TOO_MANY_REQUESTS).body(new ApiError("ENROLLMENT_RATE_LIMITED")); }

    public record CreateEnrollmentRequest(String agentName) {}
    public record RedeemEnrollmentRequest(String credential, String publicKey, String proof) {}
    public record EnrollmentResponse(UUID enrollmentId, String credential, java.time.Instant expiresAt) {}
    public record EnrollmentRedeemedResponse(UUID agentId, String name, String state, String enrollmentKeyFingerprint,
                                             String certificatePem, String certificateSerial, String certificateFingerprint,
                                             java.time.Instant certificateExpiresAt) {}
    public record RotateCertificateRequest(String publicKey, String proof) {}
    public record CertificateResponse(UUID agentId, String certificatePem, String serialNumber,
                                      String fingerprint, java.time.Instant expiresAt) {}
    public record DesiredStateRequest(String desiredState) {}
    public record ApiError(String code) {}
}
