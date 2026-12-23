package com.coltrack.agentmanager.security;

import org.bouncycastle.asn1.ASN1Encodable;
import org.bouncycastle.asn1.ASN1ObjectIdentifier;
import org.bouncycastle.asn1.DEROctetString;
import org.bouncycastle.asn1.x500.X500Name;
import org.bouncycastle.asn1.x509.BasicConstraints;
import org.bouncycastle.asn1.x509.ExtendedKeyUsage;
import org.bouncycastle.asn1.x509.Extension;
import org.bouncycastle.asn1.x509.GeneralName;
import org.bouncycastle.asn1.x509.GeneralNames;
import org.bouncycastle.asn1.x509.KeyPurposeId;
import org.bouncycastle.asn1.x509.KeyUsage;
import org.bouncycastle.cert.X509CertificateHolder;
import org.bouncycastle.cert.jcajce.JcaX509CertificateConverter;
import org.bouncycastle.cert.jcajce.JcaX509ExtensionUtils;
import org.bouncycastle.cert.jcajce.JcaX509v3CertificateBuilder;
import org.bouncycastle.openssl.jcajce.JcaPEMWriter;
import org.bouncycastle.operator.ContentSigner;
import org.bouncycastle.operator.jcajce.JcaContentSignerBuilder;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.io.ByteArrayOutputStream;
import java.io.FileInputStream;
import java.io.OutputStreamWriter;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.security.KeyFactory;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.PrivateKey;
import java.security.PublicKey;
import java.security.SecureRandom;
import java.security.cert.X509Certificate;
import java.security.spec.X509EncodedKeySpec;
import java.time.Duration;
import java.time.Instant;
import java.util.Base64;
import java.util.Date;
import java.util.HexFormat;
import java.util.UUID;

@Component
public class LocalPkiCertificateIssuer implements AgentCertificateIssuer {
    private static final SecureRandom RANDOM = new SecureRandom();
    private final String keyStorePath;
    private final String keyStorePassword;
    private final String keyAlias;
    private final Duration certificateTtl;

    public LocalPkiCertificateIssuer(
            @Value("${agent-manager.pki.key-store:}") String keyStorePath,
            @Value("${agent-manager.pki.key-store-password:}") String keyStorePassword,
            @Value("${agent-manager.pki.key-alias:agent-manager-ca}") String keyAlias,
            @Value("${agent-manager.pki.certificate-ttl:PT24H}") Duration certificateTtl) {
        if (certificateTtl.isNegative() || certificateTtl.isZero() || certificateTtl.compareTo(Duration.ofDays(7)) > 0)
            throw new IllegalArgumentException("Agent certificate TTL must be between zero and seven days");
        this.keyStorePath = keyStorePath;
        this.keyStorePassword = keyStorePassword;
        this.keyAlias = keyAlias;
        this.certificateTtl = certificateTtl;
    }

    @Override
    public IssuedCertificate issue(UUID agentId, UUID tenantId, PublicKey publicKey) {
        if (!"EdDSA".equalsIgnoreCase(publicKey.getAlgorithm()) && !"Ed25519".equalsIgnoreCase(publicKey.getAlgorithm()))
            throw new IllegalArgumentException("Only Ed25519 agent keys are accepted");
        try {
            CaMaterial ca = loadCa();
            Instant now = Instant.now();
            Instant notBefore = now.minusSeconds(30);
            Instant expiresAt = now.plus(certificateTtl);
            BigInteger serial = new BigInteger(159, RANDOM).setBit(158);
            X500Name issuer = X500Name.getInstance(ca.certificate().getSubjectX500Principal().getEncoded());
            X500Name subject = new X500Name("CN=" + agentId);
            var builder = new JcaX509v3CertificateBuilder(issuer, serial, Date.from(notBefore), Date.from(expiresAt), subject, publicKey);
            JcaX509ExtensionUtils extensions = new JcaX509ExtensionUtils();
            builder.addExtension(Extension.basicConstraints, true, new BasicConstraints(false));
            builder.addExtension(Extension.keyUsage, true, new KeyUsage(KeyUsage.digitalSignature));
            builder.addExtension(Extension.extendedKeyUsage, true, new ExtendedKeyUsage(KeyPurposeId.id_kp_clientAuth));
            builder.addExtension(Extension.subjectKeyIdentifier, false, extensions.createSubjectKeyIdentifier(publicKey));
            builder.addExtension(Extension.authorityKeyIdentifier, false, extensions.createAuthorityKeyIdentifier(ca.certificate()));
            builder.addExtension(Extension.subjectAlternativeName, false,
                    new GeneralNames(new GeneralName(GeneralName.uniformResourceIdentifier, "urn:coltrack:tenant:" + tenantId + ":agent:" + agentId)));
            ContentSigner signer = new JcaContentSignerBuilder(signatureAlgorithm(ca.privateKey())).build(ca.privateKey());
            X509Certificate certificate = new JcaX509CertificateConverter().getCertificate(builder.build(signer));
            certificate.verify(ca.certificate().getPublicKey());
            certificate.checkValidity(Date.from(now));
            String pem = pem(certificate, ca.certificate());
            return new IssuedCertificate(pem, serial.toString(16), sha256(certificate.getEncoded()),
                    sha256(publicKey.getEncoded()), notBefore, expiresAt);
        } catch (RuntimeException error) {
            throw error;
        } catch (Exception error) {
            throw new IllegalStateException("Agent certificate issuance failed", error);
        }
    }

    public PublicKey decodeAgentPublicKey(String encodedPublicKey) {
        try {
            byte[] encoded = Base64.getUrlDecoder().decode(encodedPublicKey);
            if (encoded.length > 1024) throw new IllegalArgumentException("Agent public key is invalid");
            return KeyFactory.getInstance("Ed25519").generatePublic(new X509EncodedKeySpec(encoded));
        } catch (Exception error) {
            throw new IllegalArgumentException("Agent public key is invalid", error);
        }
    }

    private CaMaterial loadCa() throws Exception {
        if (keyStorePath.isBlank() || keyStorePassword.isBlank())
            throw new IllegalStateException("Agent Manager local issuing CA PKCS#12 configuration is required");
        KeyStore store = KeyStore.getInstance("PKCS12");
        try (FileInputStream input = new FileInputStream(keyStorePath)) {
            store.load(input, keyStorePassword.toCharArray());
        }
        if (!(store.getKey(keyAlias, keyStorePassword.toCharArray()) instanceof PrivateKey privateKey)
                || !(store.getCertificate(keyAlias) instanceof X509Certificate certificate))
            throw new IllegalStateException("Configured Agent Manager CA alias is not a private-key certificate entry");
        certificate.checkValidity();
        if (certificate.getBasicConstraints() < 0) throw new IllegalStateException("Configured issuer certificate is not a CA");
        boolean[] keyUsage = certificate.getKeyUsage();
        if (keyUsage != null && (keyUsage.length <= 5 || !keyUsage[5]))
            throw new IllegalStateException("Configured issuer certificate cannot sign certificates");
        return new CaMaterial(privateKey, certificate);
    }

    private static String signatureAlgorithm(PrivateKey key) {
        return switch (key.getAlgorithm().toUpperCase(java.util.Locale.ROOT)) {
            case "RSA" -> "SHA256withRSA";
            case "EC" -> "SHA256withECDSA";
            case "ED25519", "EDDSA" -> "Ed25519";
            default -> throw new IllegalStateException("Unsupported Agent Manager CA signing key type");
        };
    }

    private static String sha256(byte[] bytes) throws Exception {
        return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
    }

    private static String pem(X509Certificate leaf, X509Certificate ca) throws Exception {
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        try (JcaPEMWriter writer = new JcaPEMWriter(new OutputStreamWriter(output, StandardCharsets.US_ASCII))) {
            writer.writeObject(leaf);
            writer.writeObject(ca);
        }
        return output.toString(StandardCharsets.US_ASCII);
    }

    private record CaMaterial(PrivateKey privateKey, X509Certificate certificate) {}
}
