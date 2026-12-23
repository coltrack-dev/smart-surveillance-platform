ALTER TABLE agent_manager.agent_camera_assignments
    ADD COLUMN assigned BOOLEAN NOT NULL DEFAULT TRUE;

CREATE INDEX agent_assignments_current_idx
    ON agent_manager.agent_camera_assignments (tenant_id, agent_id, camera_id)
    WHERE assigned = TRUE;
