ALTER TABLE media_credentials
    ADD COLUMN agent_id UUID,
    ADD COLUMN assignment_generation BIGINT,
    ADD COLUMN session_epoch BIGINT,
    ADD COLUMN observed_state VARCHAR(24),
    ADD COLUMN observed_session_id VARCHAR(128),
    ADD COLUMN observed_at TIMESTAMPTZ;

ALTER TABLE media_credentials
    ADD CONSTRAINT ck_media_credential_agent_binding CHECK (
        (agent_id IS NULL AND assignment_generation IS NULL AND session_epoch IS NULL
            AND observed_state IS NULL AND observed_session_id IS NULL AND observed_at IS NULL)
        OR (agent_id IS NOT NULL AND action = 'PUBLISH' AND assignment_generation > 0
            AND session_epoch >= 0 AND expires_at IS NOT NULL)
    ),
    ADD CONSTRAINT ck_media_credential_observed_state CHECK (
        observed_state IS NULL OR observed_state IN ('CONNECTING', 'PUBLISHING', 'STOPPED', 'FAILED')
    );

CREATE INDEX ix_media_credentials_agent_grants
    ON media_credentials (agent_id, camera_id, assignment_generation, session_epoch, state)
    WHERE agent_id IS NOT NULL;

CREATE TABLE media_credential_sessions (
    connection_id UUID PRIMARY KEY,
    credential_id UUID NOT NULL REFERENCES media_credentials (credential_id),
    tenant_id UUID NOT NULL,
    agent_id UUID NOT NULL,
    camera_id UUID NOT NULL,
    assignment_generation BIGINT NOT NULL CHECK (assignment_generation > 0),
    session_epoch BIGINT NOT NULL CHECK (session_epoch >= 0),
    rtsp_session_id UUID,
    state VARCHAR(16) NOT NULL CHECK (state IN ('CONNECTING', 'PUBLISHING', 'CLOSED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    closed_at TIMESTAMPTZ,
    CONSTRAINT ck_media_credential_session_state CHECK ((state = 'CLOSED') = (closed_at IS NOT NULL))
);

CREATE INDEX ix_media_credential_sessions_reconcile
    ON media_credential_sessions (credential_id, state, updated_at);

CREATE UNIQUE INDEX uk_media_credential_single_publisher
    ON media_credential_sessions (credential_id)
    WHERE state <> 'CLOSED';
