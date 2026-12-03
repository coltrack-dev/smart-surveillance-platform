package com.coltrack.gateway.security;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

@Component
@ConfigurationProperties(prefix = "streaming.rate-limit")
public class PlaybackRateLimitProperties {
    private final Policy sessionAdmission = new Policy(0.10, 6);
    private final Policy grantIssuanceRenewal = new Policy(0.50, 10);
    private final Policy metadata = new Policy(2.0, 20);
    private final Policy hls = new Policy(10.0, 30);
    private final Policy sessionRelease = new Policy(1.0, 10);

    public Policy getSessionAdmission() { return sessionAdmission; }
    public Policy getGrantIssuanceRenewal() { return grantIssuanceRenewal; }
    public Policy getMetadata() { return metadata; }
    public Policy getHls() { return hls; }
    public Policy getSessionRelease() { return sessionRelease; }

    public static class Policy {
        private double replenishPerSecond;
        private int burstCapacity;

        public Policy() {}
        public Policy(double replenishPerSecond, int burstCapacity) {
            this.replenishPerSecond = replenishPerSecond;
            this.burstCapacity = burstCapacity;
        }
        public double getReplenishPerSecond() { return replenishPerSecond; }
        public void setReplenishPerSecond(double value) { this.replenishPerSecond = value; }
        public int getBurstCapacity() { return burstCapacity; }
        public void setBurstCapacity(int value) { this.burstCapacity = value; }
        public long ttlMillis() {
            return Math.max(60_000L, Math.min(3_600_000L,
                    (long) Math.ceil((burstCapacity / replenishPerSecond) * 2_000)));
        }
    }
}
