package com.coltrack.streamservice.client;

import com.coltrack.identity.security.TenantWorkloadJwt;
import com.coltrack.streamservice.security.TenantWorkloadTokenService;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.UUID;

/** Fail-closed lookup of current Agent lifecycle, session epoch and Camera assignment. */
@Component
public class AgentManagerMediaAuthorizationClient {
    private final RestClient client;
    private final TenantWorkloadTokenService tokens;

    public AgentManagerMediaAuthorizationClient(RestClient.Builder builder,
            @Value("${streaming.agent-manager-url:http://agent-manager-service:8092}") String baseUrl,
            TenantWorkloadTokenService tokens) {
        this.client = builder.baseUrl(baseUrl).build();
        this.tokens = tokens;
    }

    public boolean isCurrentAssignment(UUID tenantId, UUID agentId, UUID cameraId,
                                       long sessionEpoch, long assignmentGeneration) {
        try {
            var response = client.get().uri("/internal/v1/stream/media-assignment")
                    .headers(headers -> headers.setBearerAuth(tokens.issueAgentMediaAssignmentCheck(
                            tenantId, agentId, cameraId, sessionEpoch, assignmentGeneration)))
                    .retrieve().body(AssignmentResponse.class);
            return response != null && response.authorized();
        } catch (RuntimeException unavailableOrDenied) {
            return false;
        }
    }

    public record AssignmentResponse(boolean authorized) {}
}
