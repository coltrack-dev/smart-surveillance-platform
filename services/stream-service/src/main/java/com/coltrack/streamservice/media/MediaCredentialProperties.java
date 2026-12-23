package com.coltrack.streamservice.media;

import jakarta.annotation.PostConstruct;
import org.springframework.boot.context.properties.ConfigurationProperties;

import java.util.Base64;

@ConfigurationProperties(prefix = "streaming.media-credentials")
public class MediaCredentialProperties {
    /** INTERNAL preserves shared principals; SCOPED uses per-Camera credentials. */
    private String mode = "internal";
    /** Must match the authentication mode configured on the paired MediaMTX instance. */
    private String mediaMtxAuthMethod = "internal";
    /** Base64-encoded 256-bit AES key. Empty keeps unused credential issuance disabled by default. */
    private String encryptionKey = "";
    /** Exact MediaMTX source address on the dedicated internal callback network; blank denies callback use. */
    private String callbackPeerAddress = "";
    private String controlApiUrl = "";
    private String controlApiUsername = "";
    private String controlApiPassword = "";

    public String getMode() { return mode; }
    public void setMode(String mode) { this.mode = mode; }
    public boolean isScoped() { return "scoped".equalsIgnoreCase(mode); }
    public String getMediaMtxAuthMethod() { return mediaMtxAuthMethod; }
    public void setMediaMtxAuthMethod(String mediaMtxAuthMethod) { this.mediaMtxAuthMethod = mediaMtxAuthMethod; }
    public String getEncryptionKey() { return encryptionKey; }
    public void setEncryptionKey(String encryptionKey) { this.encryptionKey = encryptionKey; }
    public String getCallbackPeerAddress() { return callbackPeerAddress; }
    public void setCallbackPeerAddress(String callbackPeerAddress) { this.callbackPeerAddress = callbackPeerAddress; }
    public String getControlApiUrl() { return controlApiUrl; }
    public void setControlApiUrl(String controlApiUrl) { this.controlApiUrl = controlApiUrl; }
    public String getControlApiUsername() { return controlApiUsername; }
    public void setControlApiUsername(String controlApiUsername) { this.controlApiUsername = controlApiUsername; }
    public String getControlApiPassword() { return controlApiPassword; }
    public void setControlApiPassword(String controlApiPassword) { this.controlApiPassword = controlApiPassword; }

    @PostConstruct
    void validate() {
        if (!"internal".equalsIgnoreCase(mode) && !"scoped".equalsIgnoreCase(mode)) {
            throw new IllegalStateException("STREAMING_MEDIA_CREDENTIALS_MODE must be internal or scoped");
        }
        String requiredAuthMethod = isScoped() ? "http" : "internal";
        if (!requiredAuthMethod.equalsIgnoreCase(mediaMtxAuthMethod)) {
            throw new IllegalStateException("Media credential mode and MediaMTX authentication method must match");
        }
        if (isScoped()) {
            if (encryptionKey == null || encryptionKey.isBlank()) {
                throw new IllegalStateException("Scoped media credential encryption key must be base64 for 32 bytes");
            }
            try {
                byte[] key = Base64.getDecoder().decode(encryptionKey);
                if (key.length != 32 || !Base64.getEncoder().encodeToString(key).equals(encryptionKey)) {
                    throw new IllegalStateException("Scoped media credential encryption key must be base64 for 32 bytes");
                }
            } catch (IllegalArgumentException invalidKey) {
                throw new IllegalStateException("Scoped media credential encryption key must be base64 for 32 bytes");
            }
            if (callbackPeerAddress == null || callbackPeerAddress.isBlank()
                    || callbackPeerAddress.chars().anyMatch(Character::isWhitespace)) {
                throw new IllegalStateException("Scoped media credentials require a numeric callback peer address");
            }
            String[] octets = callbackPeerAddress.split("\\.", -1);
            if (octets.length != 4) throw new IllegalStateException("Scoped media credentials require a numeric callback peer address");
            for (String octet : octets) {
                try {
                    if (!octet.matches("[0-9]{1,3}") || Integer.parseInt(octet) > 255
                            || (octet.length() > 1 && octet.startsWith("0"))) {
                        throw new IllegalStateException("Scoped media credentials require a numeric callback peer address");
                    }
                } catch (NumberFormatException invalidAddress) {
                    throw new IllegalStateException("Scoped media credentials require a numeric callback peer address");
                }
            }
        }
    }
}
