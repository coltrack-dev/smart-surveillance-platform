package com.coltrack.agentmanager.security;

import com.coltrack.identity.security.TenantWorkloadJwt;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.security.oauth2.jwt.JwtEncoder;
import org.springframework.stereotype.Component;

import java.time.Instant;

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
}
