package com.coltrack.streamservice.controller;

import com.coltrack.streamservice.media.MediaCredentialConfiguration;
import com.coltrack.streamservice.security.StreamingResourceSecurityConfiguration;
import com.coltrack.streamservice.service.MediaCredentialService;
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
        "streaming.media-credentials.callback-peer-address=172.30.250.2"
})
@Import({StreamingResourceSecurityConfiguration.class, MediaCredentialConfiguration.class})
class MediaMtxAuthHttpSecurityTest {
    private static final String ID = "00000000-0000-0000-0000-000000000001";
    private static final String SECRET = "synthetic-media-secret-not-valid";

    @Autowired
    MockMvc mvc;

    @MockitoBean
    MediaCredentialService credentials;

    @MockitoBean
    JdbcTemplate jdbcTemplate;

    @Test
    void trustedMediaPeerCanAuthorizeAndCorrectActionAndPathReachCredentialService() throws Exception {
        when(credentials.authorize(ID, SECRET, com.coltrack.streamservice.media.MediaCredentialAction.PUBLISH,
                "00000000-0000-0000-0000-000000000002/00000000-0000-0000-0000-000000000003"))
                .thenReturn(true);

        mvc.perform(post("/internal/media-auth/authorize")
                        .with(request -> { request.setRemoteAddr("172.30.250.2"); return request; })
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(requestBody("publish", "rtsp",
                                "00000000-0000-0000-0000-000000000002/00000000-0000-0000-0000-000000000003")))
                .andExpect(status().isNoContent())
                .andExpect(content().string(""));

        verify(credentials).authorize(ID, SECRET, com.coltrack.streamservice.media.MediaCredentialAction.PUBLISH,
                "00000000-0000-0000-0000-000000000002/00000000-0000-0000-0000-000000000003");

        String legacyCameraPath = "00000000-0000-0000-0000-000000000003";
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
                requestBody(ID, "wrong-synthetic-secret", "read", "hls", "00000000-0000-0000-0000-000000000002/00000000-0000-0000-0000-000000000003"),
                requestBody("00000000-0000-0000-0000-000000000099", SECRET, "read", "hls", "00000000-0000-0000-0000-000000000002/00000000-0000-0000-0000-000000000003"),
                requestBody("read", "hls", "00000000-0000-0000-0000-000000000002/00000000-0000-0000-0000-000000000003"),
                requestBody("read", "hls", "00000000-0000-0000-0000-000000000099/00000000-0000-0000-0000-000000000003"),
                requestBody("publish", "rtsp", "00000000-0000-0000-0000-000000000002/00000000-0000-0000-0000-000000000004"),
                requestBody("read", "hls", "../00000000-0000-0000-0000-000000000003"),
                requestBody("read", "hls", "00000000-0000-0000-0000-000000000002/00000000-0000-0000-0000-000000000003/extra"),
                requestBody("api", "rtsp", "00000000-0000-0000-0000-000000000002/00000000-0000-0000-0000-000000000003"),
                requestBody("publish", "hls", "00000000-0000-0000-0000-000000000002/00000000-0000-0000-0000-000000000003")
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
