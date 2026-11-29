package com.coltrack.streamservice.client.dto.agent;

public record AgentOutput(
        String type,
        String url
) {
    public static AgentOutput rtsp(String url) {
        return new AgentOutput("RTSP", url);
    }

    @Override
    public String toString() {
        return "AgentOutput[type=" + type + ", url=<redacted>]";
    }
}
