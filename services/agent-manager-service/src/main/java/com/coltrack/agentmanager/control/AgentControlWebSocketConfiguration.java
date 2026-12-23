package com.coltrack.agentmanager.control;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.web.socket.config.annotation.EnableWebSocket;
import org.springframework.web.socket.config.annotation.WebSocketConfigurer;
import org.springframework.web.socket.config.annotation.WebSocketHandlerRegistry;
import org.springframework.web.socket.server.standard.ServletServerContainerFactoryBean;

@Configuration
@EnableWebSocket
@EnableScheduling
public class AgentControlWebSocketConfiguration implements WebSocketConfigurer {
    private final AgentControlWebSocketHandler handler;
    private final AgentControlHandshakeInterceptor handshake;

    public AgentControlWebSocketConfiguration(AgentControlWebSocketHandler handler, AgentControlHandshakeInterceptor handshake) {
        this.handler = handler;
        this.handshake = handshake;
    }

    @Override
    public void registerWebSocketHandlers(WebSocketHandlerRegistry registry) {
        registry.addHandler(handler, "/control/v1").addInterceptors(handshake);
    }

    @Bean
    ServletServerContainerFactoryBean agentControlSocketLimits() {
        ServletServerContainerFactoryBean container = new ServletServerContainerFactoryBean();
        container.setMaxTextMessageBufferSize(64 * 1024);
        container.setMaxBinaryMessageBufferSize(0);
        container.setMaxSessionIdleTimeout(60_000L);
        return container;
    }
}
