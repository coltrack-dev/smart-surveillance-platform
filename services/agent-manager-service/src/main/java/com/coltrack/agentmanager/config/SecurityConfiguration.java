package com.coltrack.agentmanager.config;

import jakarta.servlet.DispatcherType;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configurers.AbstractHttpConfigurer;
import org.springframework.security.oauth2.jwt.JwtDecoders;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import com.coltrack.identity.security.TenantWorkloadJwt;
import org.springframework.core.annotation.Order;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.security.web.SecurityFilterChain;

@Configuration
public class SecurityConfiguration {
    @Bean
    JwtDecoder agentManagerStreamWorkloadDecoder(@Value("${agent-manager.internal-workload-secret:}") String secret) {
        return TenantWorkloadJwt.scopedWorkloadDecoder(TenantWorkloadJwt.decodeSecret(secret),
                TenantWorkloadJwt.ISSUER, TenantWorkloadJwt.AGENT_MANAGER_MEDIA_AUDIENCE);
    }

    @Bean
    JwtDecoder agentManagerJwtDecoder(@Value("${spring.security.oauth2.resourceserver.jwt.issuer-uri}") String issuer) {
        if (issuer == null || issuer.isBlank()) throw new IllegalStateException("OIDC issuer is required");
        return JwtDecoders.fromIssuerLocation(issuer);
    }

    @Bean
    @Order(1)
    SecurityFilterChain agentManagerStreamWorkloadApi(HttpSecurity http, JwtDecoder agentManagerStreamWorkloadDecoder) throws Exception {
        return http.securityMatcher("/internal/v1/stream/**")
                .csrf(AbstractHttpConfigurer::disable)
                .authorizeHttpRequests(auth -> auth.anyRequest().authenticated())
                .oauth2ResourceServer(oauth -> oauth.jwt(jwt -> jwt.decoder(agentManagerStreamWorkloadDecoder)))
                .build();
    }

    @Bean
    @Order(2)
    SecurityFilterChain agentManagerApi(HttpSecurity http,
            @Qualifier("agentManagerJwtDecoder") JwtDecoder agentManagerJwtDecoder) throws Exception {
        return http.csrf(AbstractHttpConfigurer::disable)
                .authorizeHttpRequests(auth -> auth
                        .dispatcherTypeMatchers(DispatcherType.ERROR).permitAll()
                        .requestMatchers("/actuator/health", "/actuator/health/**", "/actuator/info").permitAll()
                        .requestMatchers("/api/v1/enrollments/redeem").permitAll()
                        .requestMatchers("/api/v1/**").authenticated()
                        .anyRequest().denyAll())
                .oauth2ResourceServer(oauth -> oauth.jwt(jwt -> jwt.decoder(agentManagerJwtDecoder)))
                .build();
    }
}
