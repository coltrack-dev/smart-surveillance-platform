package com.coltrack.identity.security;

import com.nimbusds.jose.proc.SecurityContext;
import com.nimbusds.jose.jwk.source.ImmutableSecret;
import org.springframework.security.oauth2.core.DelegatingOAuth2TokenValidator;
import org.springframework.security.oauth2.core.OAuth2TokenValidator;
import org.springframework.security.oauth2.core.OAuth2TokenValidatorResult;
import org.springframework.security.oauth2.jose.jws.MacAlgorithm;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.jwt.JwtClaimsSet;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.security.oauth2.jwt.JwtEncoder;
import org.springframework.security.oauth2.jwt.JwtEncoderParameters;
import org.springframework.security.oauth2.jwt.JwtValidators;
import org.springframework.security.oauth2.jwt.NimbusJwtDecoder;
import org.springframework.security.oauth2.jwt.NimbusJwtEncoder;
import org.springframework.security.oauth2.jwt.JwsHeader;

import javax.crypto.SecretKey;
import javax.crypto.spec.SecretKeySpec;
import java.util.Base64;
import java.util.List;
import java.util.UUID;

/** Short-lived signed service delegation carrying a trusted tenant context to Camera service. */
public final class TenantWorkloadJwt {
    public static final String ISSUER = "https://stream-service.internal";
    public static final String AUDIENCE = "camera-service";
    public static final String TENANT_CLAIM = "tenant_id";
    public static final String SCOPE_CLAIM = "scope";
    public static final String OWNERSHIP_LOOKUP_SCOPE = "camera.ownership.read";
    public static final String AGENT_MANAGER_ISSUER = "https://agent-manager-service.internal";
    public static final String MEDIA_AGENT_ID_CLAIM = "agent_id";
    public static final String MEDIA_CAMERA_ID_CLAIM = "camera_id";
    public static final String MEDIA_SESSION_EPOCH_CLAIM = "session_epoch";
    public static final String MEDIA_ASSIGNMENT_GENERATION_CLAIM = "assignment_generation";
    public static final String MEDIA_SCOPE_CLAIM = "scope";
    public static final String STREAM_SERVICE_MEDIA_AUDIENCE = "stream-service";
    public static final String AGENT_MANAGER_MEDIA_AUDIENCE = "agent-manager-service";
    public static final String MEDIA_ISSUE_SCOPE = "agent.media.issue";
    public static final String MEDIA_RENEW_SCOPE = "agent.media.renew";
    public static final String MEDIA_REVOKE_SCOPE = "agent.media.revoke";
    public static final String MEDIA_OBSERVED_SCOPE = "agent.media.observed";
    public static final String MEDIA_ASSIGNMENT_CHECK_SCOPE = "agent.media.assignment.read";

    private TenantWorkloadJwt() {}

    public static byte[] decodeSecret(String base64Secret) {
        if (base64Secret == null || base64Secret.isBlank()) {
            throw new IllegalStateException("STREAMING_INTERNAL_JWT_SECRET is required in OIDC mode");
        }
        byte[] secret;
        try {
            secret = Base64.getDecoder().decode(base64Secret);
        } catch (IllegalArgumentException exception) {
            throw new IllegalStateException("STREAMING_INTERNAL_JWT_SECRET must be base64 encoded", exception);
        }
        if (secret.length < 32) throw new IllegalStateException("STREAMING_INTERNAL_JWT_SECRET must contain at least 32 bytes");
        return secret;
    }

    public static JwtEncoder encoder(byte[] secret) {
        SecretKey key = new SecretKeySpec(secret, "HmacSHA256");
        return new NimbusJwtEncoder(new ImmutableSecret<SecurityContext>(key));
    }

    public static JwtDecoder decoder(byte[] secret) {
        NimbusJwtDecoder decoder = NimbusJwtDecoder.withSecretKey(new SecretKeySpec(secret, "HmacSHA256"))
                .macAlgorithm(MacAlgorithm.HS256).build();
        OAuth2TokenValidator<Jwt> issuerAndTimes = JwtValidators.createDefaultWithIssuer(ISSUER);
        OAuth2TokenValidator<Jwt> audienceAndTenant = jwt ->
                jwt.getAudience().contains(AUDIENCE) && validTenant(jwt.getClaim(TENANT_CLAIM))
                        ? OAuth2TokenValidatorResult.success()
                        : OAuth2TokenValidatorResult.failure(new org.springframework.security.oauth2.core.OAuth2Error("invalid_token"));
        decoder.setJwtValidator(new DelegatingOAuth2TokenValidator<>(issuerAndTimes, audienceAndTenant));
        return decoder;
    }

    public static JwtDecoder ownershipLookupDecoder(byte[] secret) {
        NimbusJwtDecoder decoder = NimbusJwtDecoder.withSecretKey(new SecretKeySpec(secret, "HmacSHA256"))
                .macAlgorithm(MacAlgorithm.HS256).build();
        OAuth2TokenValidator<Jwt> issuer = jwt ->
                (ISSUER.equals(jwt.getIssuer().toString()) || AGENT_MANAGER_ISSUER.equals(jwt.getIssuer().toString()))
                        ? OAuth2TokenValidatorResult.success()
                        : OAuth2TokenValidatorResult.failure(new org.springframework.security.oauth2.core.OAuth2Error("invalid_token"));
        OAuth2TokenValidator<Jwt> audienceAndScope = jwt ->
                jwt.getAudience().contains(AUDIENCE) && OWNERSHIP_LOOKUP_SCOPE.equals(jwt.getClaim(SCOPE_CLAIM))
                        ? OAuth2TokenValidatorResult.success()
                        : OAuth2TokenValidatorResult.failure(new org.springframework.security.oauth2.core.OAuth2Error("invalid_token"));
        decoder.setJwtValidator(new DelegatingOAuth2TokenValidator<>(JwtValidators.createDefault(), issuer, audienceAndScope));
        return decoder;
    }

    /** Decoder for a narrowly scoped Agent Manager or Stream Service workload assertion. */
    public static JwtDecoder scopedWorkloadDecoder(byte[] secret, String expectedIssuer, String expectedAudience) {
        NimbusJwtDecoder decoder = NimbusJwtDecoder.withSecretKey(new SecretKeySpec(secret, "HmacSHA256"))
                .macAlgorithm(MacAlgorithm.HS256).build();
        OAuth2TokenValidator<Jwt> validator = jwt -> expectedIssuer.equals(jwt.getIssuer().toString())
                && jwt.getAudience().contains(expectedAudience)
                && validTenant(jwt.getClaim(TENANT_CLAIM))
                && validUuid(jwt.getClaim(MEDIA_AGENT_ID_CLAIM))
                && validUuid(jwt.getClaim(MEDIA_CAMERA_ID_CLAIM))
                && nonNegativeLong(jwt.getClaim(MEDIA_SESSION_EPOCH_CLAIM))
                && positiveLong(jwt.getClaim(MEDIA_ASSIGNMENT_GENERATION_CLAIM))
                && jwt.getClaim(MEDIA_SCOPE_CLAIM) instanceof String scope && scope.startsWith("agent.media.")
                ? OAuth2TokenValidatorResult.success()
                : OAuth2TokenValidatorResult.failure(new org.springframework.security.oauth2.core.OAuth2Error("invalid_token"));
        decoder.setJwtValidator(new DelegatingOAuth2TokenValidator<>(JwtValidators.createDefault(), validator));
        return decoder;
    }

    public static String issueMediaAssertion(JwtEncoder encoder, String issuer, String audience,
                                             UUID tenantId, UUID agentId, UUID cameraId,
                                             long sessionEpoch, long assignmentGeneration,
                                             String scope, java.time.Instant now) {
        if (tenantId == null || agentId == null || cameraId == null || sessionEpoch < 0
                || assignmentGeneration < 1 || scope == null || !scope.startsWith("agent.media."))
            throw new IllegalArgumentException("Invalid media workload assertion");
        JwtClaimsSet claims = JwtClaimsSet.builder().issuer(issuer).subject(agentId.toString())
                .audience(List.of(audience)).issuedAt(now).expiresAt(now.plusSeconds(30))
                .claim(TENANT_CLAIM, tenantId.toString())
                .claim(MEDIA_AGENT_ID_CLAIM, agentId.toString())
                .claim(MEDIA_CAMERA_ID_CLAIM, cameraId.toString())
                .claim(MEDIA_SESSION_EPOCH_CLAIM, sessionEpoch)
                .claim(MEDIA_ASSIGNMENT_GENERATION_CLAIM, assignmentGeneration)
                .claim(MEDIA_SCOPE_CLAIM, scope).build();
        return encoder.encode(JwtEncoderParameters.from(JwsHeader.with(MacAlgorithm.HS256).build(), claims)).getTokenValue();
    }

    public static String issue(JwtEncoder encoder, UUID tenantId, java.time.Instant now) {
        JwtClaimsSet claims = JwtClaimsSet.builder()
                .issuer(ISSUER).subject("stream-service").audience(List.of(AUDIENCE))
                .issuedAt(now).expiresAt(now.plusSeconds(60)).claim(TENANT_CLAIM, tenantId.toString()).build();
        return encoder.encode(JwtEncoderParameters.from(JwsHeader.with(MacAlgorithm.HS256).build(), claims)).getTokenValue();
    }

    public static String issueOwnershipLookup(JwtEncoder encoder, java.time.Instant now) {
        JwtClaimsSet claims = JwtClaimsSet.builder()
                .issuer(ISSUER).subject("stream-service").audience(List.of(AUDIENCE))
                .issuedAt(now).expiresAt(now.plusSeconds(60)).claim(SCOPE_CLAIM, OWNERSHIP_LOOKUP_SCOPE).build();
        return encoder.encode(JwtEncoderParameters.from(JwsHeader.with(MacAlgorithm.HS256).build(), claims)).getTokenValue();
    }

    public static String issueAgentManagerOwnershipLookup(JwtEncoder encoder, java.time.Instant now) {
        JwtClaimsSet claims = JwtClaimsSet.builder()
                .issuer(AGENT_MANAGER_ISSUER).subject("agent-manager-service").audience(List.of(AUDIENCE))
                .issuedAt(now).expiresAt(now.plusSeconds(60)).claim(SCOPE_CLAIM, OWNERSHIP_LOOKUP_SCOPE).build();
        return encoder.encode(JwtEncoderParameters.from(JwsHeader.with(MacAlgorithm.HS256).build(), claims)).getTokenValue();
    }

    public static UUID tenantId(Jwt jwt) {
        Object claim = jwt.getClaim(TENANT_CLAIM);
        if (claim instanceof String value) {
            try { return UUID.fromString(value); } catch (IllegalArgumentException ignored) { }
        }
        throw new IllegalArgumentException("Verified workload token must contain tenant context");
    }

    public static boolean isOwnershipLookup(Jwt jwt) {
        return jwt != null && OWNERSHIP_LOOKUP_SCOPE.equals(jwt.getClaim(SCOPE_CLAIM))
                && (ISSUER.equals(jwt.getIssuer().toString()) || AGENT_MANAGER_ISSUER.equals(jwt.getIssuer().toString()))
                && jwt.getAudience().contains(AUDIENCE);
    }

    private static boolean validTenant(Object claim) {
        if (!(claim instanceof String value)) return false;
        try { UUID.fromString(value); return true; } catch (IllegalArgumentException ignored) { return false; }
    }

    private static boolean validUuid(Object claim) {
        if (!(claim instanceof String value)) return false;
        try { UUID.fromString(value); return true; } catch (IllegalArgumentException ignored) { return false; }
    }

    private static boolean nonNegativeLong(Object claim) {
        return claim instanceof Number number && number.longValue() >= 0;
    }

    private static boolean positiveLong(Object claim) {
        return claim instanceof Number number && number.longValue() > 0;
    }
}
