package com.coltrack.agentmanager.security;

import com.coltrack.identity.security.TenantWorkloadJwt;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.security.oauth2.jwt.JwtEncoder;
import org.springframework.stereotype.Component;

import java.time.Instant;
import java.util.UUID;

@Component
public class AgentManagerWorkloadTokenService {
    private final String encodedSecret;
    private volatile JwtEncoder encoder;

    public AgentManagerWorkloadTokenService(@Value("${agent-manager.internal-workload-secret:}") String encodedSecret) {
        this.encodedSecret = encodedSecret;
    }

    public String issueCameraOwnershipLookup() {
        JwtEncoder current = encoder;
        if (current == null) {
            synchronized (this) {
                current = encoder;
                if (current == null) encoder = current = TenantWorkloadJwt.encoder(TenantWorkloadJwt.decodeSecret(encodedSecret));
            }
        }
        return TenantWorkloadJwt.issueAgentManagerOwnershipLookup(current, Instant.now());
    }

    public String issueMediaAssertion(UUID tenantId, UUID agentId, UUID cameraId, long sessionEpoch,
                                      long assignmentGeneration, String scope) {
        JwtEncoder current = encoder;
        if (current == null) {
            synchronized (this) {
                current = encoder;
                if (current == null) encoder = current = TenantWorkloadJwt.encoder(TenantWorkloadJwt.decodeSecret(encodedSecret));
            }
        }
        return TenantWorkloadJwt.issueMediaAssertion(current, TenantWorkloadJwt.AGENT_MANAGER_ISSUER,
                TenantWorkloadJwt.STREAM_SERVICE_MEDIA_AUDIENCE, tenantId, agentId, cameraId,
                sessionEpoch, assignmentGeneration, scope, Instant.now());
    }
}
