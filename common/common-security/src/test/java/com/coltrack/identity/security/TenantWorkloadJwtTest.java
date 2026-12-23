package com.coltrack.identity.security;

import org.junit.jupiter.api.Test;
import org.springframework.security.oauth2.jwt.JwtException;
import java.time.Instant;
import java.util.Base64;
import java.util.UUID;
import static org.junit.jupiter.api.Assertions.*;

class TenantWorkloadJwtTest {
    @Test
    void signedWorkloadTokenCarriesValidatedTenantContext() {
        byte[] secret = new byte[32];
        String token = TenantWorkloadJwt.issue(TenantWorkloadJwt.encoder(secret), UUID.randomUUID(), Instant.now());
        var jwt = TenantWorkloadJwt.decoder(secret).decode(token);
        assertEquals(TenantWorkloadJwt.ISSUER, jwt.getIssuer().toString());
        assertEquals(TenantWorkloadJwt.AUDIENCE, jwt.getAudience().getFirst());
        assertDoesNotThrow(() -> UUID.fromString(jwt.getClaimAsString(TenantWorkloadJwt.TENANT_CLAIM)));
    }

    @Test
    void decoderRejectsModifiedSignatureAndMissingTenant() {
        byte[] secret = new byte[32];
        String token = TenantWorkloadJwt.issue(TenantWorkloadJwt.encoder(secret), UUID.randomUUID(), Instant.now());
        String[] parts = token.split("\\.");
        parts[2] = (parts[2].charAt(0) == 'A' ? "B" : "A") + parts[2].substring(1);
        assertThrows(JwtException.class, () -> TenantWorkloadJwt.decoder(secret).decode(String.join(".", parts)));
        assertThrows(IllegalStateException.class, () -> TenantWorkloadJwt.decodeSecret(Base64.getEncoder().encodeToString(new byte[16])));
    }

    @Test
    void ownershipLookupTokenHasNarrowScopeAndNoTenantClaim() {
        byte[] secret = new byte[32];
        var encoder = TenantWorkloadJwt.encoder(secret);
        String token = TenantWorkloadJwt.issueOwnershipLookup(encoder, Instant.now());

        var ownershipJwt = TenantWorkloadJwt.ownershipLookupDecoder(secret).decode(token);
        assertEquals(TenantWorkloadJwt.OWNERSHIP_LOOKUP_SCOPE,
                ownershipJwt.getClaimAsString(TenantWorkloadJwt.SCOPE_CLAIM));
        assertNull(ownershipJwt.getClaim(TenantWorkloadJwt.TENANT_CLAIM));
        assertThrows(JwtException.class, () -> TenantWorkloadJwt.decoder(secret).decode(token));
    }

    @Test
    void ownershipLookupAcceptsOnlyTheRegisteredManagerServiceIssuers() {
        byte[] secret = new byte[32];
        var encoder = TenantWorkloadJwt.encoder(secret);
        var decoder = TenantWorkloadJwt.ownershipLookupDecoder(secret);

        var stream = decoder.decode(TenantWorkloadJwt.issueOwnershipLookup(encoder, Instant.now()));
        var manager = decoder.decode(TenantWorkloadJwt.issueAgentManagerOwnershipLookup(encoder, Instant.now()));
        assertEquals(TenantWorkloadJwt.ISSUER, stream.getIssuer().toString());
        assertEquals(TenantWorkloadJwt.AGENT_MANAGER_ISSUER, manager.getIssuer().toString());

        String tenantWorkload = TenantWorkloadJwt.issue(encoder, UUID.randomUUID(), Instant.now());
        assertThrows(JwtException.class, () -> decoder.decode(tenantWorkload));
    }

    @Test
    void scopedMediaWorkloadAssertionsBindAudienceOperationAgentCameraEpochAndGeneration() {
        byte[] secret = new byte[32];
        var encoder = TenantWorkloadJwt.encoder(secret);
        UUID tenant = UUID.randomUUID();
        UUID agent = UUID.randomUUID();
        UUID camera = UUID.randomUUID();
        String token = TenantWorkloadJwt.issueMediaAssertion(encoder, TenantWorkloadJwt.AGENT_MANAGER_ISSUER,
                TenantWorkloadJwt.STREAM_SERVICE_MEDIA_AUDIENCE, tenant, agent, camera, 7, 12,
                TenantWorkloadJwt.MEDIA_ISSUE_SCOPE, Instant.now());
        var decoder = TenantWorkloadJwt.scopedWorkloadDecoder(secret, TenantWorkloadJwt.AGENT_MANAGER_ISSUER,
                TenantWorkloadJwt.STREAM_SERVICE_MEDIA_AUDIENCE);
        var jwt = decoder.decode(token);

        assertEquals(tenant.toString(), jwt.getClaimAsString(TenantWorkloadJwt.TENANT_CLAIM));
        assertEquals(agent.toString(), jwt.getClaimAsString(TenantWorkloadJwt.MEDIA_AGENT_ID_CLAIM));
        assertEquals(camera.toString(), jwt.getClaimAsString(TenantWorkloadJwt.MEDIA_CAMERA_ID_CLAIM));
        assertEquals(7L, ((Number) jwt.getClaim(TenantWorkloadJwt.MEDIA_SESSION_EPOCH_CLAIM)).longValue());
        assertEquals(12L, ((Number) jwt.getClaim(TenantWorkloadJwt.MEDIA_ASSIGNMENT_GENERATION_CLAIM)).longValue());
        assertThrows(JwtException.class, () -> TenantWorkloadJwt.scopedWorkloadDecoder(secret,
                TenantWorkloadJwt.AGENT_MANAGER_ISSUER, TenantWorkloadJwt.AGENT_MANAGER_MEDIA_AUDIENCE).decode(token));
    }
}
