package com.coltrack.cameraservice.security;

import com.coltrack.cameraservice.config.CameraSecurityConfiguration;
import java.util.concurrent.atomic.AtomicBoolean;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.SpringBootConfiguration;
import org.springframework.boot.autoconfigure.EnableAutoConfiguration;
import org.springframework.boot.autoconfigure.jdbc.DataSourceAutoConfiguration;
import org.springframework.boot.autoconfigure.orm.jpa.HibernateJpaAutoConfiguration;
import org.springframework.boot.autoconfigure.kafka.KafkaAutoConfiguration;
import org.springframework.boot.autoconfigure.flyway.FlywayAutoConfiguration;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Import;
import org.springframework.boot.actuate.health.Health;
import org.springframework.boot.actuate.health.HealthIndicator;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@SpringBootTest(
        classes = CameraActuatorSecurityRegressionTest.TestApplication.class,
        webEnvironment = SpringBootTest.WebEnvironment.MOCK,
        properties = {
                "app.security.mode=oidc",
                "app.security.oidc.issuer-uri=https://issuer.example/realms/streaming",
                "app.security.oidc.jwk-set-uri=https://issuer.example/realms/streaming/protocol/openid-connect/certs",
                "app.security.oidc.audience=streaming-api",
                "app.security.internal.workload-secret=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
                "management.endpoint.health.probes.enabled=true",
                "management.endpoint.health.show-details=never",
                "management.endpoint.health.group.readiness.include=readinessState,cameraDependency",
                "management.endpoints.web.exposure.include=health,info",
                "spring.autoconfigure.exclude="
                        + "org.springframework.boot.autoconfigure.jdbc.DataSourceAutoConfiguration,"
                        + "org.springframework.boot.autoconfigure.orm.jpa.HibernateJpaAutoConfiguration,"
                        + "org.springframework.boot.autoconfigure.kafka.KafkaAutoConfiguration,"
                        + "org.springframework.boot.autoconfigure.flyway.FlywayAutoConfiguration"
        })
@AutoConfigureMockMvc
class CameraActuatorSecurityRegressionTest {
    private static final AtomicBoolean DEPENDENCY_READY = new AtomicBoolean(true);

    @Autowired MockMvc mvc;

    @BeforeEach
    void dependencyStartsHealthy() {
        DEPENDENCY_READY.set(true);
    }

    @Test
    void actuatorProbeHandlersExistAndReadinessReflectsDependencyFailure() throws Exception {
        mvc.perform(get("/actuator/health/liveness")).andExpect(status().isOk());
        mvc.perform(get("/actuator/health/readiness")).andExpect(status().isOk());

        DEPENDENCY_READY.set(false);
        mvc.perform(get("/actuator/health/readiness")).andExpect(status().isServiceUnavailable());
        mvc.perform(get("/actuator/health/liveness")).andExpect(status().isOk());
    }

    @Test
    void metricsCameraApiAndDirectErrorEndpointRemainProtected() throws Exception {
        mvc.perform(get("/actuator/prometheus")).andExpect(status().isUnauthorized());
        mvc.perform(get("/api/camera-probe")).andExpect(status().isUnauthorized());
        mvc.perform(get("/error")).andExpect(status().isUnauthorized());
    }

    @SpringBootConfiguration
    @EnableAutoConfiguration(exclude = {
            DataSourceAutoConfiguration.class,
            HibernateJpaAutoConfiguration.class,
            KafkaAutoConfiguration.class,
            FlywayAutoConfiguration.class
    })
    @Import({CameraSecurityConfiguration.class, ProbeRoutes.class, DependencyHealthConfiguration.class})
    static class TestApplication {}

    @TestConfiguration
    static class DependencyHealthConfiguration {
        @Bean
        HealthIndicator cameraDependency() {
            return () -> DEPENDENCY_READY.get() ? Health.up().build() : Health.down().build();
        }
    }

    @RestController
    static class ProbeRoutes {
        @GetMapping("/actuator/prometheus")
        String metrics() { return "private-metrics"; }

        @GetMapping("/api/camera-probe")
        String cameraApi() { return "protected-api"; }
    }
}
