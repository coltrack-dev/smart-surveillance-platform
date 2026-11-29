-- Let the WebSocket runtime resolve persisted Camera ownership without granting
-- it direct access to Camera tables. The function owner is camera_migrator.
CREATE OR REPLACE FUNCTION public.resolve_camera_tenant(p_camera_id UUID)
RETURNS UUID
LANGUAGE SQL
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT c.tenant_id
    FROM public.cameras c
    WHERE c.id = p_camera_id
      AND c.tenant_id IS NOT NULL
    LIMIT 1
$$;

REVOKE ALL ON FUNCTION public.resolve_camera_tenant(UUID) FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'websocket_runtime') THEN
        GRANT USAGE ON SCHEMA public TO websocket_runtime;
        GRANT EXECUTE ON FUNCTION public.resolve_camera_tenant(UUID) TO websocket_runtime;
    END IF;
END;
$$;
