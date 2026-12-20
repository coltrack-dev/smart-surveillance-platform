# Phase 4.6A — Camera Telemetry variable recovery

## Dashboard behavior

Camera Telemetry provisions `camera_id` first and `tenant_id` second. Both use the stable Prometheus datasource UID `prometheus`, refresh on dashboard load, keep URL synchronization enabled, and default to an explicit **All** selection. Their queries are independent: the camera selector reads `video_ingest_camera_process_running` from the authenticated Agent scrape; the tenant selector reads trusted `streaming_playback_delivery_bytes_total` tenant labels. Each selector accepts UUID-shaped values only. The All value is the UUID regex, so it cannot match the `unattributed` sentinel or arbitrary labels.

Camera panels use regex matchers and do not refer to `tenant_id`. This keeps MediaMTX and Agent panels queryable when no playback or edge samples exist. Tenant-filtered edge panels use a regex matcher and remain No data until tenant-attributed delivery samples exist. Agent metrics have `camera_id` but no `tenant_id`; no tenant ownership is inferred or attached to Agent series.

The default All selection makes the dashboard usable when Grafana has not persisted an individual variable choice. A `var-camera_id` or `var-tenant_id` URL parameter still selects a concrete UUID; invalid or absent options do not synthesize data. With no viewers, authorized playback sessions, application-served bytes, errors, restarts and recovery events can correctly show No data. MediaMTX path counters and Agent process metrics remain visible when those sources expose samples. After authorized playback, Stream Service playback series may appear independently of the tenant edge series.

## Tenant source boundary

The only currently trusted tenant-labelled telemetry in the provisioned metrics is `streaming_playback_delivery_bytes_total`, which represents application/edge-attributed delivery data only when emitted. Current production probes found no samples from that family. The Agent does not export tenant labels; MediaMTX canonical path names encode tenant and camera in a path string, but the dashboard intentionally does not infer tenant identity from that string. Tenant selection therefore has an All mode but no concrete tenant options until a trusted tenant-labelled metric is present. Public edge accounting remains deferred and is not substituted with MediaMTX egress or application-served HLS bytes.

## Phase 4.6A diagnosis and production metadata

On iMac18-2, Grafana and Prometheus were healthy, all eight configured scrape targets were UP, the datasource health was OK, and the provisioned dashboard matched the then-current `main` JSON. Direct Prometheus variable-equivalent requests returned one camera value and zero tenant values in the default 15-minute range. MediaMTX had a ready path and RX/TX series; Agent CPU, RSS, uptime, running, progress and published-output series existed. No current authorized playback session or application-served-byte series existed.

The earlier application-preservation failure did not indicate changed container IDs. Read-only `docker inspect` comparison found all 13 application service IDs present and unchanged. The sole difference against the stored baseline was `video-ingest-agent` `RestartCount`, from 0 to 4. Its current state was running/healthy. The reason for those restarts was not inferred. No container was restarted to recreate the old baseline.

Sanitized source evidence is stored in [`phase46a-production-camera-telemetry-diagnostics-20261220`](../../acceptance-evidence/phase46a-production-camera-telemetry-diagnostics-20261220/).

## Verification record

The focused regression is `scripts.tests.test_mediamtx_camera_telemetry_dashboard`. It checks datasource/order/refresh/URL-sync, default All values and UUID regexes, variable independence, camera-scoped MediaMTX and Agent queries, tenant-scoped edge queries, no-data semantics and existing telemetry panels. Record runtime All-mode and authorized playback checks in the Phase 4.6A evidence directory; do not treat source tests as production playback evidence.

## Dashboard correction and runtime recheck

The provisioned variable records previously had empty `current` values, no initial selection and `includeAll: false`. This left the dashboard dependent on a populated variable result before panel interpolation. The current Camera ID query did return a value through Prometheus, so the original backend/data-source outage hypothesis was rejected. The dashboard now defaults both selectors to All, explicitly enables dashboard-load refresh and URL synchronization, and uses a UUID-only All regex. Camera ID reads the Agent process-running family directly; MediaMTX/Agent panels use camera regex matching and do not depend on tenant labels. Tenant values remain sourced only from trusted delivery telemetry and never from Agent or a parsed MediaMTX path.

Grafana's own datasource proxy returned HTTP 200 and one Camera ID value and HTTP 200 with zero Tenant ID values. The installed dashboard API returned provisioned=true, both current selections as All, and UID `prometheus` on both variables. Grafana-proxied All and one-camera queries returned MediaMTX ready/RX/TX and Agent CPU/RSS/uptime series. With no active HLS viewers, authorized-session gauges returned a zero-valued series, application-byte rates had no positive values, and tenant edge queries returned no series. This is the expected no-viewer/no-edge state.

The existing Ansible `camera-telemetry` action installed the dashboard JSON through the configured dashboard provider and synchronized its read-only acceptance helper. Its first acceptance attempt exposed a helper gate that required positive application-served bytes and incorrectly failed without a viewer. The gate now requires live Agent process telemetry and successful query responses, while treating playback/restart/failure event series as optional. A second action copied the updated helper/dashboard and all acceptance checks passed; no application or monitoring service was restarted/recreated, and no credentials or volumes changed.

The existing protected OIDC playback smoke token was expired by about 9.5 hours. Refresh would rotate and rewrite its credential file, so authorized HLS playback was not run. The no-viewer state, variable execution and panel queries were verified; HLS-positive telemetry remains pending a fresh authorized token.
