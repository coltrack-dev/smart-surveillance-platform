package com.coltrack.agentmanager.camera;

import com.coltrack.agentmanager.security.AgentManagerWorkloadTokenService;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.UUID;

@Component
public class CameraOwnershipClient {
    private final RestClient client;
    private final AgentManagerWorkloadTokenService tokens;

    public CameraOwnershipClient(RestClient.Builder builder,
                                 @Value("${agent-manager.camera-service-url}") String baseUrl,
                                 AgentManagerWorkloadTokenService tokens) {
        this.client = builder.baseUrl(baseUrl).build();
        this.tokens = tokens;
    }

    public boolean isOwnedBy(UUID cameraId, UUID tenantId) {
        CameraOwnership ownership = client.get().uri("/internal/cameras/{id}/ownership", cameraId)
                .headers(headers -> headers.setBearerAuth(tokens.issueCameraOwnershipLookup()))
                .retrieve().body(CameraOwnership.class);
        return ownership != null && cameraId.equals(ownership.cameraId())
                && tenantId.equals(ownership.tenantId()) && "ACTIVE".equals(ownership.state());
    }

    public record CameraOwnership(UUID cameraId, UUID tenantId, String state) {}
}
