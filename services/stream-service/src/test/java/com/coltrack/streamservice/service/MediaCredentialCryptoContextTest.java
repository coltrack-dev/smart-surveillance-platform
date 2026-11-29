package com.coltrack.streamservice.service;

import com.coltrack.streamservice.media.MediaCredentialProperties;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Import;

import static org.assertj.core.api.Assertions.assertThat;

class MediaCredentialCryptoContextTest {
    private final ApplicationContextRunner contextRunner = new ApplicationContextRunner()
            .withUserConfiguration(CryptoConfiguration.class)
            .withPropertyValues("streaming.media-credentials.encryption-key=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=");

    @Test
    void springSelectsTheProductionConstructor() {
        contextRunner.run(context -> assertThat(context).hasSingleBean(MediaCredentialCrypto.class));
    }

    @Configuration(proxyBeanMethods = false)
    @EnableConfigurationProperties(MediaCredentialProperties.class)
    @Import(MediaCredentialCrypto.class)
    static class CryptoConfiguration {}
}
