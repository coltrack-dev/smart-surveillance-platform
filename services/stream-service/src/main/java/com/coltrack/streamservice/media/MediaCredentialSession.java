package com.coltrack.streamservice.media;

import java.util.UUID;

/** Non-secret MediaMTX RTSP connection/session reference for exact kick reconciliation. */
public record MediaCredentialSession(UUID connectionId, UUID credentialId, UUID tenantId, UUID agentId,
                                     UUID cameraId, long assignmentGeneration, long sessionEpoch,
                                     UUID rtspSessionId, String state) {}
