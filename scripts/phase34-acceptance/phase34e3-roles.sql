-- Project-local role names required by application migrations and identity grants.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'camera_runtime') THEN CREATE ROLE camera_runtime NOLOGIN; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'stream_runtime') THEN CREATE ROLE stream_runtime NOLOGIN; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'websocket_runtime') THEN CREATE ROLE websocket_runtime NOLOGIN; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'identity_runtime') THEN CREATE ROLE identity_runtime NOLOGIN; END IF;
END
$$;
