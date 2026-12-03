package com.coltrack.gateway.security;

import org.junit.jupiter.api.Test;
import org.springframework.core.io.ClassPathResource;
import org.springframework.beans.factory.config.YamlPropertiesFactoryBean;

import java.util.Properties;

import static org.junit.jupiter.api.Assertions.*;

class StreamingRouteInventoryTest {
    @Test
    void gatewayKeepsLegacyMediaRoutesButOnlyBroadcastPathsArePublicInStreaming() {
        YamlPropertiesFactoryBean yaml = new YamlPropertiesFactoryBean();
        yaml.setResources(new ClassPathResource("application.yaml"));
        Properties properties = yaml.getObject();
        assertNotNull(properties);
        var routeValues = properties.values().stream().map(String::valueOf).toList();

        assertTrue(routeValues.contains("Path=/broadcast-play/{publicId}/{fileName}"));
        assertTrue(routeValues.contains(
                "Path=/api/playback/{publicId}/token,/api/playback/{publicId}/session"));
        // These routes preserve legacy Surveillance behavior; OIDC security denies them before routing.
        assertTrue(routeValues.contains("Path=/media-hls/**"));
        assertTrue(routeValues.contains("Path=/hls/**"));
        assertFalse(routeValues.stream().anyMatch(value -> value.contains("/internal/")));
    }
}
