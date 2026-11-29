package com.coltrack.streamservice.media;

import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import java.time.Clock;

@Configuration
@EnableConfigurationProperties(MediaCredentialProperties.class)
public class MediaCredentialConfiguration {
    @Bean
    Clock mediaCredentialClock() { return Clock.systemUTC(); }
}
