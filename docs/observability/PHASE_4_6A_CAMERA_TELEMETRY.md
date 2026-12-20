# Phase 4.6A — Camera Telemetry variable recovery

## Dashboard behavior

Camera Telemetry provisions `camera_id` first and `tenant_id` second. Both use the stable Prometheus datasource UID `prometheus`, refresh on dashboard load, keep URL synchronization enabled, and default to an explicit **All** selection. Their queries are independent: the camera selector reads `video_ingest_camera_process_running` from the authenticated Agent scrape; the tenant selector reads UUID tenant labels from the Stream Service's DB-backed `streaming_playback_authorized_sessions` gauge. Each selector accepts UUID-shaped values only. The All value is the UUID regex, so it cannot match the `unattributed` sentinel or arbitrary labels.

Camera panels use regex matchers and do not refer to `tenant_id`. This keeps MediaMTX and Agent panels queryable when no playback or edge samples exist. Tenant-filtered edge panels use a regex matcher and remain No data until tenant-attributed delivery samples exist. Agent metrics have `camera_id` but no `tenant_id`; no tenant ownership is inferred or attached to Agent series.

The default All selection makes the dashboard usable when Grafana has not persisted an individual variable choice. A `var-camera_id` or `var-tenant_id` URL parameter still selects a concrete UUID; invalid or absent options do not synthesize data. With no viewers, authorized playback sessions, application-served bytes, errors, restarts and recovery events can correctly show No data. MediaMTX path counters and Agent process metrics remain visible when those sources expose samples. After authorized playback, Stream Service playback series may appear independently of the tenant edge series.

## Tenant source boundary

The trusted tenant selector source is `streaming_playback_authorized_sessions`: its tenant/camera keys are populated from DB-backed active session snapshots. It lists tenants represented by current Stream Service playback session telemetry, not every provisioned tenant. The Agent does not export tenant labels; MediaMTX canonical path names encode tenant and camera in a path string, but the dashboard intentionally does not infer tenant identity from that string. `streaming_playback_delivery_bytes_total` remains the source for edge panels and may have no samples; tenant selection does not fabricate edge traffic. Public edge accounting remains deferred and is not substituted with MediaMTX egress or application-served HLS bytes.

## Phase 4.6A diagnosis and production metadata

On iMac18-2, Grafana and Prometheus were healthy, all eight configured scrape targets were UP, the datasource health was OK, and the provisioned dashboard matched the then-current `main` JSON. Direct Prometheus variable-equivalent requests returned one camera value and zero tenant values in the default 15-minute range. MediaMTX had a ready path and RX/TX series; Agent CPU, RSS, uptime, running, progress and published-output series existed. No current authorized playback session or application-served-byte series existed.

The earlier application-preservation failure did not indicate changed container IDs. Read-only `docker inspect` comparison found all 13 application service IDs present and unchanged. The sole difference against the stored baseline was `video-ingest-agent` `RestartCount`, from 0 to 4. Its current state was running/healthy. The reason for those restarts was not inferred. No container was restarted to recreate the old baseline.

Sanitized source evidence is stored in [`phase46a-production-camera-telemetry-diagnostics-20261220`](../../acceptance-evidence/phase46a-production-camera-telemetry-diagnostics-20261220/).

## Verification record

The focused regression is `scripts.tests.test_mediamtx_camera_telemetry_dashboard`. It checks datasource/order/refresh/URL-sync, default All values and UUID regexes, independent trusted variable sources, camera-scoped MediaMTX and Agent queries, tenant-scoped edge queries, no-data semantics and existing telemetry panels. Record runtime All-mode and authorized playback checks in the Phase 4.6A evidence directory; do not treat source tests as production playback evidence.

## Dashboard correction and runtime recheck

The provisioned variable records previously had empty `current` values, no initial selection and `includeAll: false`. This left the dashboard dependent on a populated variable result before panel interpolation. The current Camera ID query did return a value through Prometheus, so the original backend/data-source outage hypothesis was rejected. The dashboard now defaults both selectors to All, explicitly enables dashboard-load refresh and URL synchronization, and uses a UUID-only All regex. Camera ID reads the Agent process-running family directly; MediaMTX/Agent panels use camera regex matching and do not depend on tenant labels. Tenant values remain sourced only from trusted delivery telemetry and never from Agent or a parsed MediaMTX path.

Grafana's own datasource proxy returned HTTP 200 and one Camera ID value and HTTP 200 with zero Tenant ID values. The installed dashboard API returned provisioned=true, both current selections as All, and UID `prometheus` on both variables. Grafana-proxied All and one-camera queries returned MediaMTX ready/RX/TX and Agent CPU/RSS/uptime series. With no active HLS viewers, authorized-session gauges returned a zero-valued series, application-byte rates had no positive values, and tenant edge queries returned no series. This is the expected no-viewer/no-edge state.

The existing Ansible `camera-telemetry` action installed the dashboard JSON through the configured dashboard provider and synchronized its read-only acceptance helper. Its first acceptance attempt exposed a helper gate that required positive application-served bytes and incorrectly failed without a viewer. The gate now requires live Agent process telemetry and successful query responses, while treating playback/restart/failure event series as optional. A second action copied the updated helper/dashboard and all acceptance checks passed; no application or monitoring service was restarted/recreated, and no credentials or volumes changed.

The existing protected OIDC playback smoke token was expired by about 9.5 hours. Refresh would rotate and rewrite its credential file, so authorized HLS playback was not run. The no-viewer state, variable execution and panel queries were verified; HLS-positive telemetry remains pending a fresh authorized token.

## Phase 4.6A.3 — correctness and dashboard refinement

### Delivery session discrepancy

The active delivery gauge is populated only after the controller successfully serves a non-empty authorized media segment. The tracker asynchronously writes the session record to Redis key `streaming:playback:telemetry:v1:active-sessions`, refreshes its exported gauge every 15 seconds, and treats records older than the default 90-second inactivity TTL as inactive. The Redis hash TTL is at least 180 seconds. Authorized playback sessions are a separate database-backed gauge and do not prove that a media segment was delivered.

The production mismatch is caused by the Redis ACL currently applied to the Stream Service user. Read-only ACL metadata showed that its key pattern allows `streaming:playback:rate:v1:*` but not `streaming:playback:telemetry:v1:*`; its command allowlist also lacks `HGETALL`, `HDEL`, and `DEL`. A read-only `HGETALL` probe returned `NOPERM`. Therefore the tracker cannot reliably write or read its Redis state, its refresh path increments the telemetry failure counter, and the active delivery gauge cannot be trusted. At the Grafana proxy observation, the Stream Service scrape was up, the failure counter had increased by 20 over five minutes, HLS application-byte rates included positive series, and the guarded delivery-session panel returned no series. This explains how application-served bytes can be present while Recent media delivery sessions is unavailable. It is not evidence that the viewer count equals the delivery count.

The dashboard now shows a Playback telemetry health panel and suppresses Recent media delivery sessions while tracker failures are present or the Stream Service scrape is unavailable. It preserves the distinction between a valid zero, no sample, and an unavailable source. No Redis ACL or application change was made. Restoring the delivery gauge requires a separately authorized ACL rollout that grants the existing app identity the telemetry key namespace and only the Redis commands required by the checked-in ACL generator, followed by a fresh authorized playback and expiry verification. No new application image is indicated by the evidence.

### Availability and presentation

Camera path availability derives readiness from MediaMTX `paths{state="ready"}` and correlates historical path counters to produce an explicit Not ready value when a known path is absent. A missing retained path sample or unavailable MediaMTX source remains Unknown. The selected-camera Grafana proxy query exposed the cause of the reported No data: the historical-counter `label_replace` expression was missing its final closing parenthesis, so Prometheus returned HTTP 400 (`unclosed left parenthesis`). The All-camera check used a simplified expression and had not caught this syntax defect. The expression was corrected, provisioned, and rechecked through the datasource proxy. Both All and a concrete selected Camera ID now return one Ready series. A focused balanced-parenthesis regression assertion covers the fix.

The dashboard uses neutral panel colors for traffic, memory, CPU and time measurements, with explicit units: bit/s, bytes, percent, and seconds. Informational panels no longer define arbitrary thresholds. FFmpeg progress is rendered as seconds since the last progress timestamp. Process and output states read Running/Stopped/Unknown and Ready/Not ready/Unknown. Compact panel geometry is covered by a no-overlap regression check.

No trusted camera display-name label was found in Agent, MediaMTX or Stream Service metrics. These series identify cameras by UUID. Resolving UUIDs to names needs a separately designed trusted metadata source and is not inferred from path text or request labels here.

### Verification and limits

The focused dashboard suite passes 16 tests. JSON parsing and `git diff --check` passed. Through Grafana's Prometheus proxy, both All and selected-camera availability returned one Ready series. MediaMTX incoming/outgoing bitrate queries returned positive series; selected-range RX/TX byte queries returned one series each; FFmpeg CPU, RSS, uptime, progress-age and output-readiness queries returned live series. Authorized playback sessions returned 1 and application-served HLS byte rate returned a positive series. Recent media delivery sessions correctly returned no series while Playback telemetry health reported 20 failures in five minutes. FFmpeg restart/failure/recovery queries parsed and returned no event series in this observation; this remains No data/Unknown where no event or gauge sample exists, while output readiness remained present. The final scoped provisioning run installed only the dashboard and its acceptance passed. No application or monitoring service was restarted or recreated.

The production snapshot had an authorized session and positive HLS application-served bytes, but a controlled viewer-to-idle expiry cycle was not run: no fresh authorized smoke token was available, and refreshing it would alter protected credential state. The production snapshot confirms viewer/application telemetry and the ACL failure mode, but does not replace a controlled authorized playback/TTL acceptance. No full deployment, application image build, service restart, credential update, or monitoring volume change was performed.

The first two broader provisioning invocations also ran the playbook's `camera-telemetry-baseline` task, which rewrote `/opt/streaming-monitoring/state/camera-telemetry-baseline.json` with a fresh application/MediaMTX snapshot. This was an unintended monitoring-state write beyond the dashboard scope. The final run was limited to dashboard copy and read-only acceptance. No baseline restoration was attempted because it would require another production state write. Full details are in the sanitized provisioning summary.

### Trusted tenant selector source

The prior selector queried `streaming_playback_delivery_bytes_total`, which had no production series even while an authorized playback gauge and application-served HLS series existed. Source review confirmed `streaming_playback_authorized_sessions` receives `tenant_id` and `camera_id` from the DB-backed active-session snapshot, while the Agent has no tenant label. The selector now uses this trusted playback metric. It may list only tenants with currently represented playback telemetry, rather than every configured tenant; edge panels still query their own edge metric and remain No data when edge data is absent. This selector-only source does not stand in for edge accounting.

Sanitized Phase 4.6A.3 results are stored in [`phase46a3-production-camera-telemetry-20261220`](../../acceptance-evidence/phase46a3-production-camera-telemetry-20261220/).
