package com.coltrack.agentmanager.control;

import com.coltrack.agentmanager.service.AgentCertificateService;
import com.coltrack.agentmanager.service.AgentCommandOutbox;
import com.coltrack.agentmanager.service.AgentManagerService;
import org.springframework.stereotype.Service;

import java.util.List;
import java.util.UUID;

@Service
public class AgentControlSessionService {
    private final AgentCertificateService certificates;
    private final AgentManagerService agents;
    private final AgentCommandOutbox commands;

    public AgentControlSessionService(AgentCertificateService certificates, AgentManagerService agents, AgentCommandOutbox commands) {
        this.certificates = certificates;
        this.agents = agents;
        this.commands = commands;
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

    public record OpenedSession(UUID agentId, UUID tenantId, String certificateFingerprint, long epoch,
                                List<AgentManagerService.ControlAssignment> desired,
                                List<AgentCommandOutbox.Command> pendingCommands) {}
}
