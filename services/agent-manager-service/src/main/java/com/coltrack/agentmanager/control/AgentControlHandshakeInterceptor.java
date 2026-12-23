package com.coltrack.agentmanager.control;

import com.coltrack.agentmanager.service.AgentCertificateService;
import org.springframework.http.server.ServerHttpRequest;
import org.springframework.http.server.ServerHttpResponse;
import org.springframework.http.server.ServletServerHttpRequest;
import org.springframework.stereotype.Component;
import org.springframework.web.socket.WebSocketHandler;
import org.springframework.web.socket.server.HandshakeInterceptor;

import java.security.MessageDigest;
import java.security.cert.CertificateExpiredException;
import java.security.cert.CertificateNotYetValidException;
import java.security.cert.X509Certificate;
import java.util.HexFormat;
import java.util.Map;
import javax.naming.ldap.LdapName;

@Component
public class AgentControlHandshakeInterceptor implements HandshakeInterceptor {
    public static final String IDENTITY_ATTRIBUTE = AgentControlHandshakeInterceptor.class.getName() + ".identity";
    private final AgentCertificateService certificates;

    public AgentControlHandshakeInterceptor(AgentCertificateService certificates) {
        this.certificates = certificates;
    }

    @Override
    public boolean beforeHandshake(ServerHttpRequest request, ServerHttpResponse response, WebSocketHandler handler,
                                   Map<String, Object> attributes) {
        if (!(request instanceof ServletServerHttpRequest servletRequest)) return false;
        Object peerChain = servletRequest.getServletRequest().getAttribute("jakarta.servlet.request.X509Certificate");
        if (!(peerChain instanceof X509Certificate[] chain) || chain.length == 0) return false;
        try {
            X509Certificate leaf = chain[0];
            leaf.checkValidity();
            String fingerprint = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(leaf.getEncoded()));
            AgentCertificateService.CertificateIdentity identity = certificates.authenticateFingerprint(fingerprint);
            if (!identity.agentId().toString().equals(commonName(leaf))) return false;
            attributes.put(IDENTITY_ATTRIBUTE, identity);
            return true;
        } catch (CertificateExpiredException | CertificateNotYetValidException invalid) {
            return false;
        } catch (Exception invalidOrUnregistered) {
            return false;
        }
    }

    @Override
    public void afterHandshake(ServerHttpRequest request, ServerHttpResponse response, WebSocketHandler handler,
                               Exception exception) { }

    private static String commonName(X509Certificate certificate) throws Exception {
        var names = new LdapName(certificate.getSubjectX500Principal().getName(javax.security.auth.x500.X500Principal.RFC2253));
        return names.getRdns().stream().filter(rdn -> "CN".equalsIgnoreCase(rdn.getType()))
                .map(rdn -> rdn.getValue().toString()).findFirst().orElse("");
    }
}
