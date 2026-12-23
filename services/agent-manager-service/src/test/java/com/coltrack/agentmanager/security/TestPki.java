package com.coltrack.agentmanager.security;

import org.bouncycastle.asn1.x500.X500Name;
import org.bouncycastle.asn1.x509.BasicConstraints;
import org.bouncycastle.asn1.x509.Extension;
import org.bouncycastle.asn1.x509.KeyUsage;
import org.bouncycastle.cert.jcajce.JcaX509CertificateConverter;
import org.bouncycastle.cert.jcajce.JcaX509v3CertificateBuilder;
import org.bouncycastle.operator.jcajce.JcaContentSignerBuilder;

import java.io.OutputStream;
import java.math.BigInteger;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.KeyStore;
import java.security.SecureRandom;
import java.security.cert.X509Certificate;
import java.time.Instant;
import java.util.Date;

public final class TestPki implements AutoCloseable {
    private static final String PASSWORD = "integration-only-password";
    private static final String ALIAS = "agent-manager-ca";
    private final Path keyStorePath;
    private final X509Certificate rootCertificate;
    private final LocalPkiCertificateIssuer issuer;

    private TestPki(Path keyStorePath, X509Certificate rootCertificate) {
        this.keyStorePath = keyStorePath;
        this.rootCertificate = rootCertificate;
        this.issuer = new LocalPkiCertificateIssuer(keyStorePath.toString(), PASSWORD, ALIAS, java.time.Duration.ofHours(24));
    }

    public static TestPki create() {
        try {
            KeyPairGenerator generator = KeyPairGenerator.getInstance("RSA");
            generator.initialize(2048);
            KeyPair pair = generator.generateKeyPair();
            X500Name name = new X500Name("CN=Agent Manager Integration Test CA");
            Instant now = Instant.now();
            var builder = new JcaX509v3CertificateBuilder(name, new BigInteger(159, new SecureRandom()).setBit(158),
                    Date.from(now.minusSeconds(60)), Date.from(now.plusSeconds(86400)), name, pair.getPublic());
            builder.addExtension(Extension.basicConstraints, true, new BasicConstraints(1));
            builder.addExtension(Extension.keyUsage, true, new KeyUsage(KeyUsage.keyCertSign | KeyUsage.cRLSign));
            X509Certificate root = new JcaX509CertificateConverter().getCertificate(
                    builder.build(new JcaContentSignerBuilder("SHA256withRSA").build(pair.getPrivate())));
            root.verify(pair.getPublic());
            KeyStore keyStore = KeyStore.getInstance("PKCS12");
            keyStore.load(null, PASSWORD.toCharArray());
            keyStore.setKeyEntry(ALIAS, pair.getPrivate(), PASSWORD.toCharArray(), new java.security.cert.Certificate[]{root});
            Path path = Files.createTempFile("agent-manager-test-ca-", ".p12");
            try (OutputStream output = Files.newOutputStream(path)) { keyStore.store(output, PASSWORD.toCharArray()); }
            return new TestPki(path, root);
        } catch (Exception failure) {
            throw new IllegalStateException("Could not create isolated test CA", failure);
        }
    }

    public LocalPkiCertificateIssuer issuer() { return issuer; }
    public X509Certificate rootCertificate() { return rootCertificate; }

    @Override
    public void close() {
        try { Files.deleteIfExists(keyStorePath); } catch (Exception ignored) { }
    }
}
