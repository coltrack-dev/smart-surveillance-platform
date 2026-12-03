package com.coltrack.streamservice.config;

import jakarta.annotation.PostConstruct;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

import java.time.Duration;

/** Resource bounds for Stream Service HLS reads from MediaMTX. */
@Component
@ConfigurationProperties(prefix = "stream.hls.proxy")
public class HlsProxyProperties {
    private Duration connectTimeout = Duration.ofSeconds(2);
    /** JDK request deadline covers connection, headers and body consumption. */
    private Duration responseTimeout = Duration.ofSeconds(6);
    private int maxPlaylistBytes = 1 * 1024 * 1024;
    private int maxInitSegmentBytes = 4 * 1024 * 1024;
    private int maxMediaSegmentBytes = 8 * 1024 * 1024;
    private int maxConcurrentRequests = 32;

    @PostConstruct
    void validate() {
        if (connectTimeout == null || connectTimeout.isZero() || connectTimeout.isNegative()
                || responseTimeout == null || responseTimeout.isZero() || responseTimeout.isNegative()
                || connectTimeout.compareTo(Duration.ofSeconds(60)) > 0
                || responseTimeout.compareTo(Duration.ofSeconds(60)) > 0
                || connectTimeout.compareTo(responseTimeout) > 0
                || maxPlaylistBytes < 1 || maxPlaylistBytes > 4 * 1024 * 1024
                || maxInitSegmentBytes < 1 || maxInitSegmentBytes > 50 * 1024 * 1024
                || maxMediaSegmentBytes < 1 || maxMediaSegmentBytes > 50 * 1024 * 1024
                || maxConcurrentRequests < 1 || maxConcurrentRequests > 128) {
            throw new IllegalStateException("Invalid HLS proxy resource bounds");
        }
    }

    public Duration getConnectTimeout() { return connectTimeout; }
    public void setConnectTimeout(Duration value) { connectTimeout = value; }
    public Duration getResponseTimeout() { return responseTimeout; }
    public void setResponseTimeout(Duration value) { responseTimeout = value; }
    public int getMaxPlaylistBytes() { return maxPlaylistBytes; }
    public void setMaxPlaylistBytes(int value) { maxPlaylistBytes = value; }
    public int getMaxInitSegmentBytes() { return maxInitSegmentBytes; }
    public void setMaxInitSegmentBytes(int value) { maxInitSegmentBytes = value; }
    public int getMaxMediaSegmentBytes() { return maxMediaSegmentBytes; }
    public void setMaxMediaSegmentBytes(int value) { maxMediaSegmentBytes = value; }
    public int getMaxConcurrentRequests() { return maxConcurrentRequests; }
    public void setMaxConcurrentRequests(int value) { maxConcurrentRequests = value; }

    public int maxBytesFor(String fileName) {
        if (fileName != null && fileName.toLowerCase(java.util.Locale.ROOT).endsWith(".m3u8"))
            return maxPlaylistBytes;
        if (fileName != null && (fileName.equalsIgnoreCase("init.mp4")
                || fileName.equalsIgnoreCase("init.m4s") || fileName.toLowerCase(java.util.Locale.ROOT).endsWith(".mp4")))
            return maxInitSegmentBytes;
        return maxMediaSegmentBytes;
    }
}
