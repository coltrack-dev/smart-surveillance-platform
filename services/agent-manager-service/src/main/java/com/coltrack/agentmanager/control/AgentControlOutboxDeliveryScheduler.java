package com.coltrack.agentmanager.control;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Component
public class AgentControlOutboxDeliveryScheduler {
    private static final Logger log = LoggerFactory.getLogger(AgentControlOutboxDeliveryScheduler.class);
    private final AgentControlConnectionRegistry connections;
    private final AgentControlWebSocketHandler handler;

    public AgentControlOutboxDeliveryScheduler(AgentControlConnectionRegistry connections,
                                               AgentControlWebSocketHandler handler) {
        this.connections = connections;
        this.handler = handler;
    }

    @Scheduled(fixedDelayString = "${agent-manager.control.outbox-scan-ms:1000}")
    public void deliverPendingCommands() {
        for (AgentControlConnectionRegistry.Connection connection : connections.activeConnections()) {
            try {
                handler.deliverPending(connection);
            } catch (Exception deliveryFailure) {
                // Keep the command durable and retry on the next scan or after reconnect.
                log.warn("Could not deliver pending control command; it remains in the durable outbox");
            }
        }
    }
}
