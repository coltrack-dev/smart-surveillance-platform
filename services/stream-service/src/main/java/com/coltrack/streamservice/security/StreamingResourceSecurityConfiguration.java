package com.coltrack.streamservice.security;

import com.coltrack.security.OidcJwtValidators;
import com.coltrack.identity.security.TenantWorkloadJwt;
import jakarta.servlet.DispatcherType;
import org.springframework.http.HttpMethod;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.security.config.Customizer;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configurers.AbstractHttpConfigurer;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.security.oauth2.jwt.NimbusJwtDecoder;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.core.annotation.Order;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.beans.factory.annotation.Qualifier;

@Configuration
@EnableConfigurationProperties(OidcSecurityProperties.class)
@ConditionalOnProperty(name = "app.security.mode", havingValue = "oidc")
public class StreamingResourceSecurityConfiguration {
    @Bean
    JwtDecoder streamServiceJwtDecoder(OidcSecurityProperties properties) {
        properties.validate();
        NimbusJwtDecoder decoder = NimbusJwtDecoder.withJwkSetUri(properties.jwkSetUri()).build();
        decoder.setJwtValidator(OidcJwtValidators.forIssuerAndAudience(
                properties.issuerUri(), properties.audience()));
        return decoder;
    }

    @Bean
    @Order(2)
    SecurityFilterChain streamServiceSecurityFilterChain(HttpSecurity http,
            @Qualifier("streamServiceJwtDecoder") JwtDecoder decoder) throws Exception {
        return http
                .csrf(AbstractHttpConfigurer::disable)
                .authorizeHttpRequests(authorize -> authorize
                        .dispatcherTypeMatchers(DispatcherType.ERROR).permitAll()
                        .requestMatchers(HttpMethod.POST, "/internal/media-auth/authorize").permitAll()
                        .requestMatchers(HttpMethod.GET, "/api/playback/{publicId}/token").permitAll()
                        .requestMatchers(HttpMethod.POST, "/api/playback/{publicId}/session").permitAll()
                        .requestMatchers(HttpMethod.DELETE, "/api/playback/{publicId}/session").permitAll()
                        .requestMatchers(HttpMethod.GET, "/broadcast-play/{publicId}/{fileName}").permitAll()
                        .requestMatchers("/internal/acceptance/**").denyAll()
                        .requestMatchers("/media-hls/**", "/hls/**", "/ws", "/ws/**").denyAll()
                        .requestMatchers("/actuator/health", "/actuator/info").permitAll()
                        .requestMatchers("/actuator/health/liveness", "/actuator/health/readiness").permitAll()
                        .anyRequest().authenticated())
                .oauth2ResourceServer(oauth -> oauth.jwt(jwt -> jwt.decoder(decoder)))
                .build();
    }

    @Bean
    JwtDecoder agentManagerMediaWorkloadDecoder(@Value("${streaming.internal.workload-secret:}") String secret) {
        return TenantWorkloadJwt.scopedWorkloadDecoder(TenantWorkloadJwt.decodeSecret(secret),
                TenantWorkloadJwt.AGENT_MANAGER_ISSUER, TenantWorkloadJwt.STREAM_SERVICE_MEDIA_AUDIENCE);
    }

    @Bean
    @Order(1)
    SecurityFilterChain agentManagerMediaWorkloadApi(HttpSecurity http, JwtDecoder agentManagerMediaWorkloadDecoder) throws Exception {
        return http.securityMatcher("/internal/v1/agent-media/**")
                .csrf(AbstractHttpConfigurer::disable)
                .authorizeHttpRequests(authorize -> authorize.anyRequest().authenticated())
                .oauth2ResourceServer(oauth -> oauth.jwt(jwt -> jwt.decoder(agentManagerMediaWorkloadDecoder)))
                .build();
    }
}
