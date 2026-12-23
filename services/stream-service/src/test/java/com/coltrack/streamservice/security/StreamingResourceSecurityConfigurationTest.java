package com.coltrack.streamservice.security;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.WebMvcTest;
import org.springframework.context.annotation.Import;
import org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.boot.autoconfigure.kafka.KafkaProperties;
import org.junit.jupiter.api.BeforeEach;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.RestController;
import jakarta.servlet.DispatcherType;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;
import static org.mockito.Mockito.when;
import java.util.Map;

@WebMvcTest(controllers = StreamingResourceSecurityConfigurationTest.ProbeController.class,
        properties = {
                "app.security.mode=oidc",
                "app.security.oidc.issuer-uri=https://issuer.example/realms/streaming",
                "app.security.oidc.jwk-set-uri=https://issuer.example/realms/streaming/protocol/openid-connect/certs",
                "app.security.oidc.audience=streaming-api",
                "streaming.internal.workload-secret=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
        })
@Import({StreamingResourceSecurityConfiguration.class,
        StreamingResourceSecurityConfigurationTest.ProbeController.class})
class StreamingResourceSecurityConfigurationTest {
    @Autowired
    MockMvc mvc;

    @MockitoBean
    JdbcTemplate jdbcTemplate;

    @MockitoBean
    KafkaProperties kafkaProperties;

    @BeforeEach
    void configureKafkaFixture() {
        when(kafkaProperties.buildProducerProperties()).thenReturn(Map.of());
    }

    @Test
    void requiresAuthenticationForManagementRoutes() throws Exception {
        mvc.perform(get("/secured")).andExpect(status().isUnauthorized());
        mvc.perform(get("/secured").with(SecurityMockMvcRequestPostProcessors.jwt()))
                .andExpect(status().isOk());
    }

    @Test
    void permitsStatusOnlyLivenessAndReadinessProbes() throws Exception {
        mvc.perform(get("/actuator/health/liveness")).andExpect(status().isOk());
        mvc.perform(get("/actuator/health/readiness")).andExpect(status().isOk());
    }

    @Test
    void permitsPlaybackPolicyRoutesAndRequiresTheirOwnGrant() throws Exception {
        mvc.perform(get("/api/playback/public-id/token")).andExpect(status().isOk());
        mvc.perform(get("/broadcast-play/public-id/index.m3u8")).andExpect(status().isOk());
        mvc.perform(get("/secured").with(request -> {
            request.setDispatcherType(DispatcherType.ERROR);
            return request;
        })).andExpect(status().isOk());
    }

    @Test
    void keepsHlsAndAcceptanceRoutesPrivate() throws Exception {
        var viewer = SecurityMockMvcRequestPostProcessors.jwt();
        mvc.perform(get("/hls/camera/index.m3u8").with(viewer)).andExpect(status().isForbidden());
        mvc.perform(get("/media-hls/camera/index.m3u8").with(viewer)).andExpect(status().isForbidden());
        mvc.perform(post("/internal/acceptance/rotation/prepare").with(viewer))
                .andExpect(status().isForbidden());
    }

    @Test
    void permitsOnlyBroadcastSessionLifecycleMethods() throws Exception {
        mvc.perform(post("/api/playback/public-id/session")).andExpect(status().isOk());
        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders
                .delete("/api/playback/public-id/session")).andExpect(status().isOk());
        mvc.perform(get("/api/playback/public-id/session")).andExpect(status().isUnauthorized());
        mvc.perform(get("/api/playback/public-id/admin")).andExpect(status().isUnauthorized());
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

        @GetMapping("/api/playback/public-id/token")
        String playbackPolicy() {
            return "Broadcast policy decides";
        }

        @GetMapping("/broadcast-play/public-id/index.m3u8")
        String broadcastPlaybackPolicy() {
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
