package com.coltrack.agentmanager.service;

import com.coltrack.agentmanager.security.AgentCertificateIssuer;
import com.coltrack.agentmanager.security.LocalPkiCertificateIssuer;
import org.springframework.dao.EmptyResultDataAccessException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.security.KeyFactory;
import java.security.MessageDigest;
import java.security.Signature;
import java.nio.charset.StandardCharsets;
import java.security.PublicKey;
import java.security.spec.X509EncodedKeySpec;
import java.time.Instant;
import java.util.Base64;
import java.util.HexFormat;
import java.util.UUID;

@Service
public class AgentCertificateService {
    private final JdbcTemplate jdbc;
    private final AgentCertificateIssuer issuer;
    private final LocalPkiCertificateIssuer keyDecoder;

    public AgentCertificateService(JdbcTemplate jdbc, AgentCertificateIssuer issuer, LocalPkiCertificateIssuer keyDecoder) {
        this.jdbc = jdbc;
        this.issuer = issuer;
        this.keyDecoder = keyDecoder;
    }

    @Transactional
    public AgentCertificateIssuer.IssuedCertificate issueForAgent(UUID tenantId, UUID agentId, String encodedPublicKey) {
        PublicKey publicKey = keyDecoder.decodeAgentPublicKey(encodedPublicKey);
        var certificate = issuer.issue(agentId, tenantId, publicKey);
        persist(tenantId, agentId, certificate);
        return certificate;
    }

    @Transactional(readOnly = true)
    public CertificateIdentity authenticateFingerprint(String fingerprint) {
        try {
            return jdbc.queryForObject("""
                    SELECT c.tenant_id, c.agent_id, c.public_key_fingerprint, c.expires_at,
                           a.lifecycle_state, a.enrollment_public_key, a.enrollment_key_fingerprint
                    FROM agent_manager.agent_certificates c
                    JOIN agent_manager.agents a ON a.tenant_id = c.tenant_id AND a.id = c.agent_id
                    WHERE c.certificate_fingerprint = ? AND c.revoked_at IS NULL AND c.expires_at > now()
                    """, (rs, row) -> {
                String state = rs.getString("lifecycle_state");
                if (!("PENDING_MTLS".equals(state) || "ACTIVE".equals(state))) throw new InvalidCertificateException();
                String encodedKey = rs.getString("enrollment_public_key");
                PublicKey key = keyDecoder.decodeAgentPublicKey(encodedKey);
                String actualKeyFingerprint = sha256(key.getEncoded());
                if (!MessageDigest.isEqual(actualKeyFingerprint.getBytes(java.nio.charset.StandardCharsets.US_ASCII),
                        rs.getString("public_key_fingerprint").getBytes(java.nio.charset.StandardCharsets.US_ASCII)))
                    throw new InvalidCertificateException();
                return new CertificateIdentity(rs.getObject("agent_id", UUID.class), rs.getObject("tenant_id", UUID.class),
                        fingerprint, state, rs.getTimestamp("expires_at").toInstant());
            }, fingerprint);
        } catch (EmptyResultDataAccessException missing) {
            throw new InvalidCertificateException();
        }
    }

    @Transactional
    public IssuedWithIdentity renew(UUID tenantId, UUID agentId, String currentFingerprint) {
        String encodedKey;
        try {
            encodedKey = jdbc.queryForObject("""
                    SELECT enrollment_public_key FROM agent_manager.agents
                    WHERE tenant_id = ? AND id = ? AND lifecycle_state IN ('PENDING_MTLS', 'ACTIVE') FOR UPDATE
                    """, String.class, tenantId, agentId);
        } catch (EmptyResultDataAccessException missing) {
            throw new AgentManagerService.AgentNotFoundException();
        }
        int revoked = jdbc.update("""
                UPDATE agent_manager.agent_certificates SET revoked_at = now(), revocation_reason = 'ROTATED'
                WHERE tenant_id = ? AND agent_id = ? AND certificate_fingerprint = ? AND revoked_at IS NULL AND expires_at > now()
                """, tenantId, agentId, currentFingerprint);
        if (revoked != 1) throw new InvalidCertificateException();
        jdbc.update("""
                UPDATE agent_manager.agents SET lifecycle_state = 'PENDING_MTLS', identity_fingerprint = NULL,
                    control_session_epoch = control_session_epoch + 1, updated_at = now()
                WHERE tenant_id = ? AND id = ?
                """, tenantId, agentId);
        var issued = issueForAgent(tenantId, agentId, encodedKey);
        audit(tenantId, agentId, null, "AGENT_CERTIFICATE_RENEWED", issued);
        return new IssuedWithIdentity(agentId, tenantId, issued);
    }

    @Transactional
    public IssuedWithIdentity rotate(UUID tenantId, UUID agentId, String encodedPublicKey, String proof, UUID actorId) {
        String currentState;
        try {
            currentState = jdbc.queryForObject("""
                    SELECT lifecycle_state FROM agent_manager.agents WHERE tenant_id = ? AND id = ? FOR UPDATE
                    """, String.class, tenantId, agentId);
        } catch (EmptyResultDataAccessException missing) {
            throw new AgentManagerService.AgentNotFoundException();
        }
        if (!("PENDING_MTLS".equals(currentState) || "ACTIVE".equals(currentState)))
            throw new AgentManagerService.AgentNotFoundException();
        PublicKey publicKey = keyDecoder.decodeAgentPublicKey(encodedPublicKey);
        String fingerprint = digestBase64Key(encodedPublicKey);
        verifyRotationProof(agentId, fingerprint, publicKey, proof);
        var issued = issuer.issue(agentId, tenantId, publicKey);
        jdbc.update("""
                UPDATE agent_manager.agent_certificates SET revoked_at = now(), revocation_reason = 'ROTATED'
                WHERE tenant_id = ? AND agent_id = ? AND revoked_at IS NULL
                """, tenantId, agentId);
        jdbc.update("""
                UPDATE agent_manager.agents SET enrollment_public_key = ?, enrollment_key_fingerprint = ?,
                    lifecycle_state = 'PENDING_MTLS', identity_fingerprint = NULL,
                    control_session_epoch = control_session_epoch + 1, updated_at = now()
                WHERE tenant_id = ? AND id = ?
                """, encodedPublicKey, fingerprint, tenantId, agentId);
        persist(tenantId, agentId, issued);
        audit(tenantId, agentId, actorId, "AGENT_CERTIFICATE_ROTATED", issued);
        return new IssuedWithIdentity(agentId, tenantId, issued);
    }

    @Transactional
    public void revoke(UUID tenantId, UUID agentId, String serialNumber, String reason, UUID actorId) {
        int changed = jdbc.update("""
                UPDATE agent_manager.agent_certificates SET revoked_at = now(), revocation_reason = ?
                WHERE tenant_id = ? AND agent_id = ? AND serial_number = ? AND revoked_at IS NULL
                """, reason, tenantId, agentId, serialNumber);
        if (changed == 0) throw new InvalidCertificateException();
        jdbc.update("""
                UPDATE agent_manager.agents SET lifecycle_state = 'PENDING_MTLS', identity_fingerprint = NULL,
                    control_session_epoch = control_session_epoch + 1, updated_at = now()
                WHERE tenant_id = ? AND id = ? AND lifecycle_state IN ('PENDING_MTLS', 'ACTIVE')
                """, tenantId, agentId);
        audit(tenantId, agentId, actorId, "AGENT_CERTIFICATE_REVOKED", serialNumber);
    }

    @Transactional
    public void revokeAll(UUID tenantId, UUID agentId, String reason) {
        jdbc.update("""
                UPDATE agent_manager.agent_certificates SET revoked_at = now(), revocation_reason = ?
                WHERE tenant_id = ? AND agent_id = ? AND revoked_at IS NULL
                """, reason, tenantId, agentId);
    }

    private void persist(UUID tenantId, UUID agentId, AgentCertificateIssuer.IssuedCertificate certificate) {
        jdbc.update("""
                INSERT INTO agent_manager.agent_certificates
                    (id, tenant_id, agent_id, serial_number, certificate_fingerprint, public_key_fingerprint,
                     certificate_pem, issued_at, not_before, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, UUID.randomUUID(), tenantId, agentId, certificate.serialNumber(), certificate.fingerprint(),
                certificate.publicKeyFingerprint(), certificate.certificatePem(), java.sql.Timestamp.from(Instant.now()),
                java.sql.Timestamp.from(certificate.notBefore()), java.sql.Timestamp.from(certificate.expiresAt()));
        audit(tenantId, agentId, null, "AGENT_CERTIFICATE_ISSUED", certificate);
    }

    private void audit(UUID tenantId, UUID agentId, UUID actorId, String event, AgentCertificateIssuer.IssuedCertificate certificate) {
        audit(tenantId, agentId, actorId, event, certificate.serialNumber() + ":" + certificate.fingerprint());
    }

    private void audit(UUID tenantId, UUID agentId, UUID actorId, String event, String detail) {
        String metadata = "{\"certificate\":\"" + detail.replace("\\", "").replace("\"", "") + "\"}";
        jdbc.update("""
                INSERT INTO agent_manager.lifecycle_events (tenant_id, agent_id, event_type, actor_id, metadata)
                VALUES (?, ?, ?, ?, ?)
                """, tenantId, agentId, event, actorId, metadata);
    }

    private static String sha256(byte[] value) {
        try { return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(value)); }
        catch (Exception impossible) { throw new IllegalStateException(impossible); }
    }

    private static String digestBase64Key(String encodedPublicKey) {
        try { return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(encodedPublicKey.getBytes(StandardCharsets.US_ASCII))); }
        catch (Exception impossible) { throw new IllegalStateException(impossible); }
    }

    private static void verifyRotationProof(UUID agentId, String fingerprint, PublicKey publicKey, String encodedProof) {
        try {
            byte[] proof = Base64.getUrlDecoder().decode(encodedProof);
            Signature verifier = Signature.getInstance("Ed25519");
            verifier.initVerify(publicKey);
            verifier.update(("AGENT_CERT_ROTATION_V1\n" + agentId + "\n" + fingerprint).getBytes(StandardCharsets.US_ASCII));
            if (!verifier.verify(proof)) throw new InvalidCertificateException();
        } catch (InvalidCertificateException invalid) {
            throw invalid;
        } catch (Exception invalid) {
            throw new InvalidCertificateException();
        }
    }

    public record CertificateIdentity(UUID agentId, UUID tenantId, String certificateFingerprint,
                                      String lifecycleState, Instant expiresAt) {}
    public record IssuedWithIdentity(UUID agentId, UUID tenantId, AgentCertificateIssuer.IssuedCertificate certificate) {}
    public static class InvalidCertificateException extends RuntimeException {}
}
