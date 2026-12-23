package com.coltrack.agentmanager.client;

import com.coltrack.agentmanager.security.AgentManagerWorkloadTokenService;
import com.coltrack.identity.security.TenantWorkloadJwt;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.Instant;
import java.util.UUID;

/** Stream Service owns credential rows and RTSP session reconciliation. */
@Component
public class StreamMediaCapabilityClient {
    private final RestClient client;
    private final AgentManagerWorkloadTokenService tokens;

    public StreamMediaCapabilityClient(RestClient.Builder builder,
            @Value("${agent-manager.stream-service-url:http://stream-service:8094}") String baseUrl,
            AgentManagerWorkloadTokenService tokens) {
        this.client = builder.baseUrl(baseUrl).build();
        this.tokens = tokens;
    }

    public PublicationCapability issue(UUID tenantId, UUID agentId, UUID cameraId, long epoch, long generation) {
        return call("POST", "/internal/v1/agent-media/capabilities", TenantWorkloadJwt.MEDIA_ISSUE_SCOPE,
                tenantId, agentId, cameraId, epoch, generation, null, PublicationCapability.class);
    }

    public PublicationCapability renew(UUID tenantId, UUID agentId, UUID cameraId, long epoch, long generation) {
        return call("PUT", "/internal/v1/agent-media/capabilities", TenantWorkloadJwt.MEDIA_RENEW_SCOPE,
                tenantId, agentId, cameraId, epoch, generation, null, PublicationCapability.class);
    }

    public void revoke(UUID tenantId, UUID agentId, UUID cameraId, long epoch, long generation) {
        call("DELETE", "/internal/v1/agent-media/capabilities", TenantWorkloadJwt.MEDIA_REVOKE_SCOPE,
                tenantId, agentId, cameraId, epoch, generation, null, Void.class);
    }

    public void report(UUID tenantId, UUID agentId, UUID cameraId, long epoch, long generation,
                       UUID credentialId, String state, String mediaSessionId) {
        call("PUT", "/internal/v1/agent-media/observed", TenantWorkloadJwt.MEDIA_OBSERVED_SCOPE,
                tenantId, agentId, cameraId, epoch, generation,
                new PublicationObservation(credentialId, state, mediaSessionId), Void.class);
    }

    private <T> T call(String method, String path, String scope, UUID tenantId, UUID agentId, UUID cameraId,
                       long epoch, long generation, Object body, Class<T> responseType) {
        String token = tokens.issueMediaAssertion(tenantId, agentId, cameraId, epoch, generation, scope);
        RestClient.RequestBodySpec request = client.method(org.springframework.http.HttpMethod.valueOf(method))
                .uri(path).headers(headers -> headers.setBearerAuth(token));
        if (body != null) request.body(body);
        return request.retrieve().body(responseType);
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
}
