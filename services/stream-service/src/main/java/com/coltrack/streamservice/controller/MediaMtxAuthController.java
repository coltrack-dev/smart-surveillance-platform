package com.coltrack.streamservice.controller;

import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaCredentialProperties;
import com.coltrack.streamservice.service.MediaCredentialService;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/internal/media-auth")
@ConditionalOnProperty(name = "app.security.mode", havingValue = "oidc")
public class MediaMtxAuthController {
    private final MediaCredentialService credentials;
    private final MediaCredentialProperties properties;

    public MediaMtxAuthController(MediaCredentialService credentials, MediaCredentialProperties properties) {
        this.credentials = credentials;
        this.properties = properties;
    }

    @PostMapping("/authorize")
    public ResponseEntity<Void> authorize(@RequestBody AuthRequest request, HttpServletRequest servletRequest) {
        String peer = properties.getCallbackPeerAddress();
        if (peer == null || peer.isBlank() || !peer.equals(servletRequest.getRemoteAddr())) {
            return ResponseEntity.status(403).build();
        }
        if (request == null || request.user() == null || request.password() == null
                || request.path() == null || request.action() == null) return ResponseEntity.status(401).build();
        MediaCredentialAction action = switch (request.action()) {
            case "publish" -> MediaCredentialAction.PUBLISH;
            case "read" -> MediaCredentialAction.READ;
            default -> null;
        };
        boolean protocolAllowed = action == MediaCredentialAction.PUBLISH
                ? "rtsp".equals(request.protocol())
                : action == MediaCredentialAction.READ
                    && ("rtsp".equals(request.protocol()) || "hls".equals(request.protocol()));
        if (!protocolAllowed) return ResponseEntity.status(401).build();
        try {
            return credentials.authorize(request.user(), request.password(), action, request.path())
                    ? ResponseEntity.noContent().build()
                    : ResponseEntity.status(401).build();
        } catch (RuntimeException rejected) {
            // MediaMTX receives the same denial for invalid credentials and authorization dependency errors.
            return ResponseEntity.status(401).build();
        }
    }

    public record AuthRequest(String user, String password, String token, String ip,
                              String action, String path, String protocol, String id,
                              String query, String userAgent) {
        @Override public String toString() {
            return "AuthRequest[user=" + user + ", action=" + action + ", path=<redacted>, credentials=<redacted>]";
        }
    }
}
