package com.coltrack.streamservice.client.dto.agent;

import java.util.UUID;

public record AgentStartPipelineRequest(
        UUID commandId,
        UUID cameraId,
        String rtspUrl,
        String transport,
        String videoMode,
        AgentOutput output,
        String outputProbeUrl,
        boolean requireOutputProbeCredentials,
        boolean reconnect
) {
    @Override
    public String toString() {
        return "AgentStartPipelineRequest[commandId=" + commandId + ", cameraId=" + cameraId
                + ", transport=" + transport + ", videoMode=" + videoMode
                + ", output=<redacted>, outputProbeUrl=<redacted>, requireOutputProbeCredentials="
                + requireOutputProbeCredentials + ", reconnect=" + reconnect + "]";
    }
}
