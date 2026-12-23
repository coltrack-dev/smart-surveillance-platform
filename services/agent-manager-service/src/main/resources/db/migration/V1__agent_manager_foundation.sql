CREATE SCHEMA IF NOT EXISTS agent_manager;

CREATE TABLE agent_manager.enrollments (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    agent_name VARCHAR(120) NOT NULL,
    token_hash CHAR(64) NOT NULL UNIQUE,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    consumed_at TIMESTAMP WITH TIME ZONE,
    created_by UUID NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    CONSTRAINT enrollment_expiry_after_create CHECK (expires_at > created_at)
);
CREATE INDEX enrollments_tenant_created_idx ON agent_manager.enrollments (tenant_id, created_at DESC);

CREATE TABLE agent_manager.agents (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    name VARCHAR(120) NOT NULL,
    lifecycle_state VARCHAR(32) NOT NULL CHECK (lifecycle_state IN ('PENDING_MTLS', 'ACTIVE', 'DISABLED', 'REVOKED')),
    enrollment_public_key TEXT NOT NULL,
    enrollment_key_fingerprint CHAR(64) NOT NULL,
    identity_fingerprint VARCHAR(128),
    control_session_epoch BIGINT NOT NULL DEFAULT 0 CHECK (control_session_epoch >= 0),
    connected_at TIMESTAMP WITH TIME ZONE,
    last_heartbeat_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id)
);
CREATE INDEX agents_tenant_created_idx ON agent_manager.agents (tenant_id, created_at DESC);

CREATE TABLE agent_manager.agent_camera_assignments (
    tenant_id UUID NOT NULL,
    agent_id UUID NOT NULL,
    camera_id UUID NOT NULL,
    desired_state VARCHAR(16) NOT NULL DEFAULT 'STOPPED' CHECK (desired_state IN ('RUNNING', 'STOPPED')),
    desired_generation BIGINT NOT NULL DEFAULT 1 CHECK (desired_generation > 0),
    assigned_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, agent_id, camera_id),
    FOREIGN KEY (tenant_id, agent_id) REFERENCES agent_manager.agents (tenant_id, id)
);
CREATE INDEX assignments_tenant_camera_idx ON agent_manager.agent_camera_assignments (tenant_id, camera_id);

CREATE TABLE agent_manager.lifecycle_events (
    id BIGSERIAL PRIMARY KEY,
    tenant_id UUID NOT NULL,
    agent_id UUID,
    event_type VARCHAR(64) NOT NULL,
    actor_id UUID,
    event_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    metadata TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX lifecycle_events_tenant_agent_idx ON agent_manager.lifecycle_events (tenant_id, agent_id, event_at DESC);
