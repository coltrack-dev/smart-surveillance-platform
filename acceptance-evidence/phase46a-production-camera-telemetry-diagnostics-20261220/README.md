# Phase 4.6A — Production Camera Telemetry Diagnostics

Read-only diagnostics of iMac18-2, recorded 2026-12-20. Machine-readable sanitized results are in `diagnostics.json`.

Prometheus and Grafana are healthy, all eight scrape targets are UP, the Prometheus datasource is healthy, and the installed provisioned dashboard matches the dashboard JSON in `main` by SHA-256. MediaMTX has one ready path with an owner match and current ingress/egress counter series. Agent per-camera CPU, RSS, uptime, running, progress and published-output series are present.

The exact Camera ID variable selector returns one value over 15 minutes, 24 hours and 30 days. Its source is Agent metrics carrying `camera_id`; Agent metrics do not carry `tenant_id`. The Tenant ID variable is sourced only from `streaming_playback_delivery_bytes_total`, and no such current samples exist. Application-served bytes and authorized-playback session series are also absent at this observation. This makes the empty Tenant ID selector expected while edge/playback telemetry is absent. It does not explain the browser-reported empty Camera ID selector: Prometheus returns a camera value and dashboard provisioning/datasource checks pass, so that remaining symptom is isolated to Grafana variable evaluation or browser state and was not reproduced by backend checks.

The dashboard defaults to the last 15 minutes. The Camera ID query returns a value in that range, so the current time range does not explain its backend availability. The installed dashboard is version 2 in Grafana and the file hash matches the current `main` JSON exactly.

A read-only acceptance helper reported its application-preservation check as FAIL because the stored baseline differs from the current container snapshot; the affected services are running healthy. It also found no current playback bytes or authorized playback sessions. No cause was inferred for the baseline mismatch.

No application or monitoring services were restarted, recreated or reconfigured. No images, volumes, credentials, databases or application data were changed. Public edge traffic was not substituted with other metrics. No test suite was run.
