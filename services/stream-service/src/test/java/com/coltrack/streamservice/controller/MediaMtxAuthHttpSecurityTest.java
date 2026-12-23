package com.coltrack.streamservice.controller;

import com.coltrack.streamservice.media.MediaCredentialConfiguration;
import com.coltrack.streamservice.security.StreamingResourceSecurityConfiguration;
import com.coltrack.streamservice.service.MediaCredentialService;
import com.coltrack.streamservice.client.AgentManagerMediaAuthorizationClient;
import org.springframework.boot.autoconfigure.kafka.KafkaProperties;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.WebMvcTest;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@WebMvcTest(controllers = MediaMtxAuthController.class, properties = {
        "app.security.mode=oidc",
        "app.security.oidc.issuer-uri=https://issuer.example/realms/streaming",
        "app.security.oidc.jwk-set-uri=https://issuer.example/realms/streaming/protocol/openid-connect/certs",
        "app.security.oidc.audience=streaming-api",
        "streaming.internal.workload-secret=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
        "streaming.media-credentials.callback-peer-address=172.30.250.2"
})
@Import({StreamingResourceSecurityConfiguration.class, MediaCredentialConfiguration.class,
        MediaMtxAuthHttpSecurityTest.KafkaPropertiesTestConfiguration.class})
class MediaMtxAuthHttpSecurityTest {
    private static final String ID = "11111111-1111-4111-8111-111111111111";
    private static final String SECRET = "synthetic-media-secret-not-valid";

    @Autowired
    MockMvc mvc;

    @MockitoBean
    MediaCredentialService credentials;

    @MockitoBean
    AgentManagerMediaAuthorizationClient manager;

    @MockitoBean
    JdbcTemplate jdbcTemplate;

    @TestConfiguration(proxyBeanMethods = false)
    @EnableConfigurationProperties(KafkaProperties.class)
    static class KafkaPropertiesTestConfiguration {}

    @Test
    void trustedMediaPeerCanAuthorizeAndCorrectActionAndPathReachCredentialService() throws Exception {
        when(credentials.authorize(ID, SECRET, com.coltrack.streamservice.media.MediaCredentialAction.PUBLISH,
                "22222222-2222-4222-8222-222222222222/33333333-3333-4333-8333-333333333333"))
                .thenReturn(true);

        mvc.perform(post("/internal/media-auth/authorize")
                        .with(request -> { request.setRemoteAddr("172.30.250.2"); return request; })
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(requestBody("publish", "rtsp",
                                "22222222-2222-4222-8222-222222222222/33333333-3333-4333-8333-333333333333")))
                .andExpect(status().isNoContent())
                .andExpect(content().string(""));

        verify(credentials).authorize(ID, SECRET, com.coltrack.streamservice.media.MediaCredentialAction.PUBLISH,
                "22222222-2222-4222-8222-222222222222/33333333-3333-4333-8333-333333333333");

        String legacyCameraPath = "33333333-3333-4333-8333-333333333333";
        when(credentials.authorize(ID, SECRET, com.coltrack.streamservice.media.MediaCredentialAction.READ,
                legacyCameraPath)).thenReturn(true);
        mvc.perform(post("/internal/media-auth/authorize")
                        .with(request -> { request.setRemoteAddr("172.30.250.2"); return request; })
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(requestBody("read", "hls", legacyCameraPath)))
                .andExpect(status().isNoContent());
    }

    @Test
    void untrustedCallerAndMissingPeerConfigurationFailClosedBeforeCredentialLookup() throws Exception {
        mvc.perform(post("/internal/media-auth/authorize")
                        .with(request -> { request.setRemoteAddr("172.30.0.15"); return request; })
                        .contentType(MediaType.APPLICATION_JSON).content(requestBody("read", "hls", "camera")))
                .andExpect(status().isForbidden())
                .andExpect(content().string(""));
        verifyNoInteractions(credentials);
    }

    @Test
    void invalidCredentialBindingsAndOwnershipDependencyFailuresReturnOpaqueDenials() throws Exception {
        when(credentials.authorize(anyString(), anyString(), any(), anyString())).thenReturn(false);

        for (String payload : new String[] {
                requestBody(ID, "wrong-synthetic-secret", "read", "hls", "22222222-2222-4222-8222-222222222222/33333333-3333-4333-8333-333333333333"),
                requestBody("99999999-9999-4999-8999-999999999999", SECRET, "read", "hls", "22222222-2222-4222-8222-222222222222/33333333-3333-4333-8333-333333333333"),
                requestBody("read", "hls", "22222222-2222-4222-8222-222222222222/33333333-3333-4333-8333-333333333333"),
                requestBody("read", "hls", "99999999-9999-4999-8999-999999999999/33333333-3333-4333-8333-333333333333"),
                requestBody("publish", "rtsp", "22222222-2222-4222-8222-222222222222/44444444-4444-4444-8444-444444444444"),
                requestBody("read", "hls", "../33333333-3333-4333-8333-333333333333"),
                requestBody("read", "hls", "22222222-2222-4222-8222-222222222222/33333333-3333-4333-8333-333333333333/extra"),
                requestBody("api", "rtsp", "22222222-2222-4222-8222-222222222222/33333333-3333-4333-8333-333333333333"),
                requestBody("publish", "hls", "22222222-2222-4222-8222-222222222222/33333333-3333-4333-8333-333333333333")
        }) {
            mvc.perform(post("/internal/media-auth/authorize")
                            .with(request -> { request.setRemoteAddr("172.30.250.2"); return request; })
                            .contentType(MediaType.APPLICATION_JSON).content(payload))
                    .andExpect(status().isUnauthorized())
                    .andExpect(content().string(org.hamcrest.Matchers.not(org.hamcrest.Matchers.containsString(SECRET))));
        }

        when(credentials.authorize(eq(ID), eq(SECRET),
                eq(com.coltrack.streamservice.media.MediaCredentialAction.READ), eq("camera")))
                .thenThrow(new IllegalStateException(SECRET));
        mvc.perform(post("/internal/media-auth/authorize")
                        .with(request -> { request.setRemoteAddr("172.30.250.2"); return request; })
                        .contentType(MediaType.APPLICATION_JSON).content(requestBody("read", "hls", "camera")))
                .andExpect(status().isUnauthorized())
                .andExpect(content().string(org.hamcrest.Matchers.not(org.hamcrest.Matchers.containsString(SECRET))));
    }

    private static String requestBody(String action, String protocol, String path) {
        return requestBody(ID, SECRET, action, protocol, path);
    }

    private static String requestBody(String user, String password, String action, String protocol, String path) {
        return "{\"user\":\"" + user + "\",\"password\":\"" + password
                + "\",\"action\":\"" + action + "\",\"protocol\":\"" + protocol
                + "\",\"path\":\"" + path + "\"}";
    }
}
