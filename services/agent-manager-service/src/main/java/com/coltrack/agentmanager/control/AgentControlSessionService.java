package com.coltrack.agentmanager.control;

import com.coltrack.agentmanager.service.AgentCertificateService;
import com.coltrack.agentmanager.service.AgentCommandOutbox;
import com.coltrack.agentmanager.service.AgentManagerService;
import com.coltrack.agentmanager.client.StreamMediaCapabilityClient;
import org.springframework.stereotype.Service;

import java.util.List;
import java.util.UUID;

@Service
public class AgentControlSessionService {
    private final AgentCertificateService certificates;
    private final AgentManagerService agents;
    private final AgentCommandOutbox commands;
    private final StreamMediaCapabilityClient media;

    public AgentControlSessionService(AgentCertificateService certificates, AgentManagerService agents,
                                      AgentCommandOutbox commands, StreamMediaCapabilityClient media) {
        this.certificates = certificates;
        this.agents = agents;
        this.commands = commands;
        this.media = media;
    }

    public OpenedSession open(String certificateFingerprint) {
        AgentCertificateService.CertificateIdentity identity = certificates.authenticateFingerprint(certificateFingerprint);
        long epoch = agents.openAuthenticatedSession(identity.tenantId(), identity.agentId(), identity.certificateFingerprint());
        List<AgentManagerService.ControlAssignment> desired = agents.controlSnapshot(identity.tenantId(), identity.agentId());
        List<AgentCommandOutbox.Command> pending = commands.synchronize(identity.tenantId(), identity.agentId(), epoch);
        return new OpenedSession(identity.agentId(), identity.tenantId(), certificateFingerprint, epoch, desired, pending);
    }

    public boolean heartbeat(OpenedSession session) {
        return agents.recordAuthenticatedHeartbeat(session.tenantId(), session.agentId(), session.epoch());
    }

    public List<AgentCommandOutbox.Command> pendingCommands(OpenedSession session) {
        if (session == null || !agents.isCurrentAuthenticatedSession(session.tenantId(), session.agentId(), session.epoch()))
            return List.of();
        return commands.pending(session.tenantId(), session.agentId(), session.epoch());
    }

    public AgentCommandOutbox.AckResult acknowledge(OpenedSession session, UUID commandId, long generation,
                                                     String state, String errorCode) {
        if (!agents.isCurrentAuthenticatedSession(session.tenantId(), session.agentId(), session.epoch()))
            return AgentCommandOutbox.AckResult.STALE;
        return commands.acknowledge(session.tenantId(), session.agentId(), session.epoch(), commandId, generation, state, errorCode);
    }

    public AgentCertificateService.IssuedWithIdentity renewCertificate(OpenedSession session) {
        if (!agents.isCurrentAuthenticatedSession(session.tenantId(), session.agentId(), session.epoch()))
            throw new AgentManagerService.AgentNotFoundException();
        return certificates.renew(session.tenantId(), session.agentId(), session.certificateFingerprint());
    }

    public void close(OpenedSession session) {
        agents.closeAuthenticatedSession(session.tenantId(), session.agentId(), session.epoch());
    }

    public StreamMediaCapabilityClient.PublicationCapability publicationCapability(OpenedSession session,
            UUID cameraId, long assignmentGeneration, boolean renewal) {
        requireCurrentAssignment(session, cameraId, assignmentGeneration);
        return renewal
                ? media.renew(session.tenantId(), session.agentId(), cameraId, session.epoch(), assignmentGeneration)
                : media.issue(session.tenantId(), session.agentId(), cameraId, session.epoch(), assignmentGeneration);
    }

    public void revokePublication(OpenedSession session, UUID cameraId, long assignmentGeneration) {
        requireCurrentSession(session);
        media.revoke(session.tenantId(), session.agentId(), cameraId, session.epoch(), assignmentGeneration);
    }

    public void reportPublication(OpenedSession session, UUID cameraId, long assignmentGeneration,
                                  UUID credentialId, String state, String mediaSessionId) {
        requireCurrentAssignment(session, cameraId, assignmentGeneration);
        media.report(session.tenantId(), session.agentId(), cameraId, session.epoch(), assignmentGeneration,
                credentialId, state, mediaSessionId);
    }

    private void requireCurrentAssignment(OpenedSession session, UUID cameraId, long generation) {
        requireCurrentSession(session);
        if (!agents.isCurrentMediaAssignment(session.tenantId(), session.agentId(), cameraId,
                session.epoch(), generation)) throw new AgentManagerService.AgentNotFoundException();
    }

    private void requireCurrentSession(OpenedSession session) {
        if (session == null || !agents.isCurrentAuthenticatedSession(session.tenantId(), session.agentId(), session.epoch()))
            throw new AgentManagerService.AgentNotFoundException();
    }

    public record OpenedSession(UUID agentId, UUID tenantId, String certificateFingerprint, long epoch,
                                List<AgentManagerService.ControlAssignment> desired,
                                List<AgentCommandOutbox.Command> pendingCommands) {}
}
