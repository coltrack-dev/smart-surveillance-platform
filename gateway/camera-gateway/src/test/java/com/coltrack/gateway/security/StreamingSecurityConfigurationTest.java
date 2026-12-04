package com.coltrack.gateway.security;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.reactive.WebFluxTest;
import org.springframework.context.annotation.Import;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.RestController;

import static org.springframework.security.test.web.reactive.server.SecurityMockServerConfigurers.mockJwt;

@WebFluxTest(controllers = StreamingSecurityConfigurationTest.ProbeController.class,
        properties = {
                "app.security.mode=oidc",
                "app.security.oidc.issuer-uri=https://issuer.example/realms/streaming",
                "app.security.oidc.jwk-set-uri=https://issuer.example/realms/streaming/protocol/openid-connect/certs",
                "app.security.oidc.audience=streaming-api",
                "streaming.edge.identity-secret=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
        })
@Import({StreamingSecurityConfiguration.class, StreamingEdgeProperties.class,
        StreamingSecurityConfigurationTest.ProbeController.class})
class StreamingSecurityConfigurationTest {
    @Autowired
    WebTestClient client;

    @Test
    void requiresAuthenticationForManagementRoutes() {
        client.get().uri("/secured")
                .exchange()
                .expectStatus().isUnauthorized();
    }

    @Test
    void permitsStatusOnlyLivenessAndReadinessProbes() {
        client.get().uri("/actuator/health/liveness").exchange().expectStatus().isOk();
        client.get().uri("/actuator/health/readiness").exchange().expectStatus().isOk();
    }

    @Test
    void authenticatedJwtCanReachManagementRoutes() {
        client.mutateWith(mockJwt())
                .get().uri("/secured")
                .exchange()
                .expectStatus().isOk();
    }

    @Test
    void deniesLegacyMediaAndAllowsWebSocketHandshakeForStompLayerAuthorization() {
        client.mutateWith(mockJwt())
                .get().uri("/media-hls/camera/index.m3u8")
                .exchange()
                .expectStatus().isForbidden();

        client.mutateWith(mockJwt())
                .get().uri("/ws")
                .exchange()
                .expectStatus().isOk();

        client.mutateWith(mockJwt()).get().uri("/hls/camera/index.m3u8")
                .exchange().expectStatus().isForbidden();
    }

    @Test
    void permitsPublicPlaybackRoutesToReachBroadcastPolicy() {
        client.get().uri("/api/playback/public-id/token")
                .exchange()
                .expectStatus().isOk();

        client.get().uri("/broadcast-play/public-id/index.m3u8")
                .exchange().expectStatus().isOk();
        client.post().uri("/api/playback/public-id/session").exchange().expectStatus().isOk();
        client.delete().uri("/api/playback/public-id/session").exchange().expectStatus().isOk();
    }

    @Test
    void doesNotExposeInternalAcceptanceOrUnreviewedPlaybackPaths() {
        client.post().uri("/internal/media-auth/authorize").exchange().expectStatus().isUnauthorized();
        client.post().uri("/internal/acceptance/rotation/prepare").exchange().expectStatus().isUnauthorized();
        client.get().uri("/api/playback/public-id/admin").exchange().expectStatus().isUnauthorized();
        client.get().uri("/broadcast-play/public-id/nested/index.m3u8")
                .exchange().expectStatus().isUnauthorized();
    }

    @RestController
    static class ProbeController {
        @GetMapping("/actuator/health/liveness")
        String liveness() { return "UP"; }

        @GetMapping("/actuator/health/readiness")
        String readiness() { return "UP"; }

        @GetMapping("/secured")
        String secured() {
            return "ok";
        }

        @GetMapping("/media-hls/camera/index.m3u8")
        String legacyHls() {
            return "must not be reached";
        }

        @GetMapping("/ws")
        String socket() {
            return "must not be reached";
        }

        @GetMapping("/api/playback/public-id/token")
        String publicPlaybackPolicyEndpoint() {
            return "public policy decides";
        }

        @GetMapping("/broadcast-play/public-id/index.m3u8")
        String publicBroadcastFile() {
            return "Broadcast grant decides";
        }

        @PostMapping("/api/playback/public-id/session")
        String admitPlaybackSession() {
            return "Broadcast policy decides";
        }

        @DeleteMapping("/api/playback/public-id/session")
        String releasePlaybackSession() {
            return "Broadcast policy decides";
        }
    }
}
