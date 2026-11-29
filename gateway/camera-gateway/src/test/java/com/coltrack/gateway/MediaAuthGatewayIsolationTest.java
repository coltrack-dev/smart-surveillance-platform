package com.coltrack.gateway;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.reactive.AutoConfigureWebTestClient;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.test.web.reactive.server.WebTestClient;

import static org.springframework.security.test.web.reactive.server.SecurityMockServerConfigurers.mockJwt;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.MOCK, properties = {
        "app.security.mode=oidc",
        "app.security.oidc.issuer-uri=https://issuer.example/realms/streaming",
        "app.security.oidc.jwk-set-uri=https://issuer.example/realms/streaming/protocol/openid-connect/certs",
        "app.security.oidc.audience=streaming-api"
})
@AutoConfigureWebTestClient
class MediaAuthGatewayIsolationTest {
    @Autowired
    WebTestClient client;

    @Test
    void authenticatedSaasUserCannotRouteToInternalMediaAuthCallback() {
        client.mutateWith(mockJwt())
                .post().uri("/internal/media-auth/authorize")
                .contentType(MediaType.APPLICATION_JSON)
                .bodyValue("{}")
                .exchange()
                .expectStatus().isNotFound();
    }
}
