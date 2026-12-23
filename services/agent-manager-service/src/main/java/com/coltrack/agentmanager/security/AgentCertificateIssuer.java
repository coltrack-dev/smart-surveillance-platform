package com.coltrack.agentmanager.security;

import java.security.PublicKey;
import java.time.Instant;
import java.util.UUID;

public interface AgentCertificateIssuer {
    IssuedCertificate issue(UUID agentId, UUID tenantId, PublicKey publicKey);

    record IssuedCertificate(String certificatePem, String serialNumber, String fingerprint,
                             String publicKeyFingerprint, Instant notBefore, Instant expiresAt) {}
}
