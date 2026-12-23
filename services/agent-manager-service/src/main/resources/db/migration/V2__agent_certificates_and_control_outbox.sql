CREATE TABLE agent_manager.agent_certificates (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    agent_id UUID NOT NULL,
    serial_number VARCHAR(64) NOT NULL UNIQUE,
    certificate_fingerprint CHAR(64) NOT NULL UNIQUE,
    public_key_fingerprint CHAR(64) NOT NULL,
    certificate_pem TEXT NOT NULL,
    issued_at TIMESTAMP WITH TIME ZONE NOT NULL,
    not_before TIMESTAMP WITH TIME ZONE NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    revoked_at TIMESTAMP WITH TIME ZONE,
    revocation_reason VARCHAR(64),
    FOREIGN KEY (tenant_id, agent_id) REFERENCES agent_manager.agents (tenant_id, id),
    CHECK (expires_at > not_before),
    CHECK ((revoked_at IS NULL AND revocation_reason IS NULL) OR revoked_at IS NOT NULL)
);
CREATE INDEX agent_certificates_agent_idx ON agent_manager.agent_certificates (tenant_id, agent_id, expires_at DESC);
CREATE UNIQUE INDEX agent_certificates_one_current_idx ON agent_manager.agent_certificates (agent_id) WHERE revoked_at IS NULL;

CREATE TABLE agent_manager.agent_commands (
    command_id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    agent_id UUID NOT NULL,
    camera_id UUID NOT NULL,
    session_epoch BIGINT NOT NULL,
    generation BIGINT NOT NULL,
    action VARCHAR(16) NOT NULL CHECK (action IN ('START', 'STOP', 'UNASSIGN')),
    idempotency_key VARCHAR(160) NOT NULL UNIQUE,
    status VARCHAR(16) NOT NULL CHECK (status IN ('PENDING', 'ACCEPTED', 'RUNNING', 'COMPLETED', 'REJECTED', 'EXPIRED', 'SUPERSEDED')),
    result_code VARCHAR(64),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    acknowledged_at TIMESTAMP WITH TIME ZONE,
    FOREIGN KEY (tenant_id, agent_id) REFERENCES agent_manager.agents (tenant_id, id),
    UNIQUE (tenant_id, agent_id, camera_id, session_epoch, generation),
    CHECK (expires_at > created_at)
);
CREATE INDEX agent_commands_delivery_idx ON agent_manager.agent_commands (agent_id, session_epoch, status, created_at);

CREATE TABLE agent_manager.request_rate_limits (
    subject_hash CHAR(64) PRIMARY KEY,
    window_started_at TIMESTAMP WITH TIME ZONE NOT NULL,
    request_count INTEGER NOT NULL CHECK (request_count > 0),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now()
);
