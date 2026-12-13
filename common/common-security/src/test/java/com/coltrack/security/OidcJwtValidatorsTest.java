package com.coltrack.security;

import org.junit.jupiter.api.Test;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.security.oauth2.jwt.JwtException;
import org.springframework.security.oauth2.jwt.NimbusJwtDecoder;
import org.springframework.security.oauth2.jwt.Jwt;
import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.crypto.RSASSASigner;
import com.nimbusds.jose.crypto.RSASSAVerifier;
import com.nimbusds.jose.jwk.gen.RSAKeyGenerator;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;

import java.time.Instant;
import java.util.Date;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.assertThrows;

class OidcJwtValidatorsTest {
    private static final String ISSUER = "https://issuer.example/realms/streaming";

    @Test
    void acceptsTokenWithExpectedIssuerAudienceAndLifetime() {
        assertFalse(OidcJwtValidators.forIssuerAndAudience(ISSUER, "streaming-api")
                .validate(jwt(ISSUER, List.of("streaming-api"), Instant.now().plusSeconds(60)))
                .hasErrors());
    }

    @Test
    void rejectsWrongIssuer() {
        assertTrue(OidcJwtValidators.forIssuerAndAudience(ISSUER, "streaming-api")
                .validate(jwt("https://attacker.example", List.of("streaming-api"),
                        Instant.now().plusSeconds(60)))
                .hasErrors());
    }

    @Test
    void rejectsWrongIssuerOnCorrectlySignedToken() throws Exception {
        var key = new RSAKeyGenerator(2048).keyID("isolated-test-key").generate();
        Instant now = Instant.now();
        JWTClaimsSet claims = new JWTClaimsSet.Builder()
                .issuer("https://wrong-issuer.example/realms/streaming")
                .subject("isolated-test-user")
                .audience("streaming-api")
                .issueTime(Date.from(now.minusSeconds(1)))
                .expirationTime(Date.from(now.plusSeconds(60)))
                .build();
        SignedJWT signed = new SignedJWT(
                new com.nimbusds.jose.JWSHeader.Builder(JWSAlgorithm.RS256)
                        .keyID(key.getKeyID()).build(), claims);
        signed.sign(new RSASSASigner(key.toPrivateKey()));

        assertTrue(signed.verify(new RSASSAVerifier(key.toRSAPublicKey())),
                "the wrong-issuer fixture must have a valid RS256 signature");

        JwtDecoder decoder = NimbusJwtDecoder.withPublicKey(key.toRSAPublicKey()).build();
        ((NimbusJwtDecoder) decoder).setJwtValidator(OidcJwtValidators.forIssuerAndAudience(ISSUER, "streaming-api"));
        assertThrows(JwtException.class, () -> decoder.decode(signed.serialize()));
    }

    @Test
    void rejectsMissingAudience() {
        assertTrue(OidcJwtValidators.forIssuerAndAudience(ISSUER, "streaming-api")
                .validate(jwt(ISSUER, List.of("other-api"), Instant.now().plusSeconds(60)))
                .hasErrors());
    }

    @Test
    void rejectsExpiredToken() {
        Instant now = Instant.now();
        Jwt expired = Jwt.withTokenValue("test-token")
                .header("alg", "RS256")
                .issuer(ISSUER)
                .subject("user-1")
                .issuedAt(now.minusSeconds(120))
                .expiresAt(now.minusSeconds(60))
                .audience(List.of("streaming-api"))
                .build();

        assertTrue(OidcJwtValidators.forIssuerAndAudience(ISSUER, "streaming-api")
                .validate(expired).hasErrors());
    }

    @Test
    void rejectsTokenBeforeNotBeforeTime() {
        Instant now = Instant.now();
        Jwt notYetValid = Jwt.withTokenValue("test-token")
                .header("alg", "RS256")
                .issuer(ISSUER)
                .subject("user-1")
                .issuedAt(now)
                .expiresAt(now.plusSeconds(120))
                .notBefore(now.plusSeconds(300))
                .audience(List.of("streaming-api"))
                .build();

        assertTrue(OidcJwtValidators.forIssuerAndAudience(ISSUER, "streaming-api")
                .validate(notYetValid).hasErrors());
    }

    private static Jwt jwt(String issuer, List<String> audience, Instant expiresAt) {
        Instant now = Instant.now();
        return Jwt.withTokenValue("test-token")
                .header("alg", "RS256")
                .issuer(issuer)
                .subject("user-1")
                .issuedAt(now.minusSeconds(1))
                .expiresAt(expiresAt)
                .audience(audience)
                .build();
    }
}
