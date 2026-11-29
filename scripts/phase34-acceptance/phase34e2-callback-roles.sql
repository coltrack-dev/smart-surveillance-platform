-- Roles referenced by Camera/Stream metadata-revocation migrations.
-- The isolated acceptance apps use PostgreSQL superuser for simplicity; these
-- NOLOGIN names satisfy the migration grants without becoming app credentials.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'camera_runtime') THEN
        CREATE ROLE camera_runtime NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'stream_runtime') THEN
        CREATE ROLE stream_runtime NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'websocket_runtime') THEN
        CREATE ROLE websocket_runtime NOLOGIN;
    END IF;
END
$$;
