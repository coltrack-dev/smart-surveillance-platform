package com.coltrack.gateway.security;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

@Component
@ConfigurationProperties(prefix = "streaming.edge")
public class StreamingEdgeProperties {
    private String identitySecret = "";
    private String trustedProxyCidrs = "";

    public String getIdentitySecret() { return identitySecret; }
    public void setIdentitySecret(String identitySecret) { this.identitySecret = identitySecret; }
    public String getTrustedProxyCidrs() { return trustedProxyCidrs; }
    public void setTrustedProxyCidrs(String trustedProxyCidrs) { this.trustedProxyCidrs = trustedProxyCidrs; }
}
