package com.coltrack.agentmanager.control;

import com.coltrack.agentmanager.service.AgentManagerService;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Component
public class AgentHeartbeatTimeoutScheduler {
    private final AgentManagerService agents;
    private final AgentControlConnectionRegistry connections;

    public AgentHeartbeatTimeoutScheduler(AgentManagerService agents, AgentControlConnectionRegistry connections) {
        this.agents = agents;
        this.connections = connections;
    }

    @Scheduled(fixedDelayString = "${agent-manager.control.timeout-scan-ms:10000}")
    public void disconnectTimedOutAgents() {
        for (AgentManagerService.StaleSession stale : agents.staleSessions()) {
            if (agents.expireSessionIfStale(stale.tenantId(), stale.agentId(), stale.epoch())) {
                connections.disconnect(stale.agentId(), "Heartbeat timeout");
            }
        }
    }
}
