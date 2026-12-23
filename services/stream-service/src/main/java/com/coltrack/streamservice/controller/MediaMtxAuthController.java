package com.coltrack.streamservice.controller;

import com.coltrack.streamservice.media.MediaCredentialAction;
import com.coltrack.streamservice.media.MediaCredentialProperties;
import com.coltrack.streamservice.client.AgentManagerMediaAuthorizationClient;
import com.coltrack.streamservice.service.MediaCredentialService;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.beans.factory.annotation.Autowired;
import java.util.UUID;

@RestController
@RequestMapping("/internal/media-auth")
@ConditionalOnProperty(name = "app.security.mode", havingValue = "oidc")
public class MediaMtxAuthController {
    private final MediaCredentialService credentials;
    private final MediaCredentialProperties properties;
    private final AgentManagerMediaAuthorizationClient manager;

    public MediaMtxAuthController(MediaCredentialService credentials, MediaCredentialProperties properties) {
        this(credentials, properties, null);
    }

    @Autowired
    public MediaMtxAuthController(MediaCredentialService credentials, MediaCredentialProperties properties,
                                  AgentManagerMediaAuthorizationClient manager) {
        this.credentials = credentials;
        this.properties = properties;
        this.manager = manager;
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
            if (!credentials.authorize(request.user(), request.password(), action, request.path()))
                return ResponseEntity.status(401).build();
            if (action == MediaCredentialAction.PUBLISH) {
                UUID credentialId;
                try { credentialId = UUID.fromString(request.user()); }
                catch (RuntimeException notAScopedCredential) { return ResponseEntity.noContent().build(); }
                var binding = credentials.agentBinding(credentialId);
                if (binding.isPresent()) {
                    var edge = binding.get();
                    if (manager == null || !manager.isCurrentAssignment(edge.tenantId(), edge.agentId(), edge.cameraId(),
                            edge.sessionEpoch(), edge.assignmentGeneration())) return ResponseEntity.status(401).build();
                    UUID connectionId;
                    try { connectionId = UUID.fromString(request.id()); }
                    catch (RuntimeException missingMediaMtxConnectionId) { return ResponseEntity.status(401).build(); }
                    if (!credentials.recordAuthorizedAgentConnection(credentialId, connectionId))
                        return ResponseEntity.status(401).build();
                }
            }
            return ResponseEntity.noContent().build();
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
