CREATE TABLE media_credentials (
    credential_id UUID PRIMARY KEY,
    camera_id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    action VARCHAR(16) NOT NULL,
    generation INTEGER NOT NULL,
    secret_hash BYTEA NOT NULL UNIQUE CHECK (octet_length(secret_hash) = 32),
    secret_nonce BYTEA NOT NULL CHECK (octet_length(secret_nonce) = 12),
    secret_ciphertext BYTEA NOT NULL,
    state VARCHAR(16) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    created_by VARCHAR(160) NOT NULL,
    updated_by VARCHAR(160) NOT NULL,
    activated_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    retirement_at TIMESTAMPTZ,
    retired_at TIMESTAMPTZ,
    expired_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL,
    active_slot BOOLEAN,
    overlap_slot BOOLEAN,
    canonical_path TEXT GENERATED ALWAYS AS (tenant_id::text || '/' || camera_id::text) STORED,
    CONSTRAINT ck_media_credential_action CHECK (action IN ('PUBLISH', 'READ')),
    CONSTRAINT ck_media_credential_generation CHECK (generation > 0),
    CONSTRAINT ck_media_credential_state CHECK (state IN ('PREPARED', 'ACTIVE', 'OVERLAP', 'RETIRED', 'EXPIRED', 'REVOKED')),
    CONSTRAINT ck_media_credential_expiry CHECK (expires_at IS NULL OR expires_at > created_at),
    CONSTRAINT ck_media_credential_overlap_expiry CHECK (state <> 'OVERLAP' OR expires_at IS NULL OR retirement_at <= expires_at),
    CONSTRAINT ck_media_credential_retired_deadline CHECK (state <> 'RETIRED' OR retired_at >= retirement_at),
    CONSTRAINT ck_media_credential_expired_deadline CHECK (state <> 'EXPIRED' OR expired_at >= expires_at),
    CONSTRAINT ck_media_credential_state_fields CHECK (
        (state = 'PREPARED' AND activated_at IS NULL AND active_slot IS NULL AND overlap_slot IS NULL AND retirement_at IS NULL AND retired_at IS NULL AND expired_at IS NULL AND revoked_at IS NULL)
        OR (state = 'ACTIVE' AND activated_at IS NOT NULL AND active_slot IS TRUE AND overlap_slot IS NULL AND retirement_at IS NULL AND retired_at IS NULL AND expired_at IS NULL AND revoked_at IS NULL)
        OR (state = 'OVERLAP' AND activated_at IS NOT NULL AND active_slot IS NULL AND overlap_slot IS TRUE AND retirement_at IS NOT NULL AND retirement_at > activated_at AND retired_at IS NULL AND expired_at IS NULL AND revoked_at IS NULL)
        OR (state = 'RETIRED' AND activated_at IS NOT NULL AND active_slot IS NULL AND overlap_slot IS NULL AND retirement_at IS NOT NULL AND retired_at IS NOT NULL AND expired_at IS NULL AND revoked_at IS NULL)
        OR (state = 'EXPIRED' AND active_slot IS NULL AND overlap_slot IS NULL AND expires_at IS NOT NULL AND expired_at IS NOT NULL AND retired_at IS NULL AND revoked_at IS NULL)
        OR (state = 'REVOKED' AND active_slot IS NULL AND overlap_slot IS NULL AND revoked_at IS NOT NULL AND expired_at IS NULL AND retired_at IS NULL)
    ),
    CONSTRAINT uk_media_credential_scope_generation UNIQUE (camera_id, action, generation),
    CONSTRAINT uk_media_credential_active_slot UNIQUE (camera_id, action, active_slot),
    CONSTRAINT uk_media_credential_overlap_slot UNIQUE (camera_id, action, overlap_slot)
);

CREATE INDEX ix_media_credentials_scope_state
    ON media_credentials (camera_id, action, state, generation DESC);

CREATE INDEX ix_media_credentials_expiry
    ON media_credentials (expires_at, credential_id)
    WHERE expires_at IS NOT NULL AND state IN ('PREPARED', 'ACTIVE', 'OVERLAP');

CREATE INDEX ix_media_credentials_retirement
    ON media_credentials (retirement_at, credential_id)
    WHERE state = 'OVERLAP';
