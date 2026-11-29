package com.coltrack.streamservice.media;

import org.springframework.boot.context.properties.ConfigurationProperties;

@ConfigurationProperties(prefix = "streaming.media-credentials")
public class MediaCredentialProperties {
    /** Base64-encoded 256-bit AES key. Empty keeps unused credential issuance disabled by default. */
    private String encryptionKey = "";
    /** Exact MediaMTX source address on the dedicated internal callback network; blank denies callback use. */
    private String callbackPeerAddress = "";

    public String getEncryptionKey() { return encryptionKey; }
    public void setEncryptionKey(String encryptionKey) { this.encryptionKey = encryptionKey; }
    public String getCallbackPeerAddress() { return callbackPeerAddress; }
    public void setCallbackPeerAddress(String callbackPeerAddress) { this.callbackPeerAddress = callbackPeerAddress; }
}
