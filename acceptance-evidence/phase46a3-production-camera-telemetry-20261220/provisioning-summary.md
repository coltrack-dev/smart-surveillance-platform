# Dashboard provisioning summary

- Target: `imac-staging` (production iMac18-2).
- Mechanism: existing `deploy/ansible/deploy-streaming-monitoring.yml` playbook. The final run was limited to the `Install only the provisioned Camera Telemetry dashboard` task and its following read-only acceptance task.
- Result: dashboard copy changed; Grafana provisioning and MediaMTX telemetry acceptance passed.
- Two earlier runs used the broader `camera-telemetry` action. Before copying the dashboard, that action ran `camera-telemetry-baseline` and rewrote `/opt/streaming-monitoring/state/camera-telemetry-baseline.json` with a fresh application/MediaMTX snapshot. No service/container was restarted or recreated. This was an unintended monitoring-state write beyond the dashboard scope; no restoration was attempted because it would require another production state write.
- The final scoped run skipped baseline capture and monitoring service deploy/reconcile tasks. No image, credential, Redis ACL, database, or volume was changed.
- Post-provision Grafana API reported the dashboard as provisioned. All-camera and concrete selected-camera availability each returned one Ready series. The tenant selector returned one value from the DB-backed authorized-session metric, and selecting it returned one authorized-session series.
- Sanitized Prometheus proxy values, Redis ACL findings, and focused test counts are in `diagnostics.json`.
