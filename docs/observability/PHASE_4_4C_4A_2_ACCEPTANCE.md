# Phase 4.4C.4A.2 combined VMware runtime acceptance

## Scope

This acceptance closes the combined runtime gate left outstanding after the separate Stream Service and Rust Agent acceptance runs. It exercises the actual monitoring-only Ansible lifecycle and `scripts/streaming-monitoring.py` network attachment helper in one isolated VMware run.

Run the version-controlled harness from the repository root:

```bash
python3 scripts/phase44c4a2-vmware-combined-acceptance.py
```

Project prefixes, network prefixes, metric target aliases/ports, and the exact expected application service inventory are configurable by command-line options. The harness refuses operational project prefixes, derives non-overlapping subnets from Docker's existing networks, uses dedicated synthetic credentials, and fails if any required existing image is unavailable. It does not build or pull images. Prometheus and Grafana stay on isolated internal networks; their APIs are queried from their own containers. The application playback endpoint is loopback-bound only.

On failure, the runner saves sanitized container diagnostics and retains both uniquely named projects for inspection. On success, it removes only those projects with `compose down --remove-orphans`; it never removes volumes. The monitoring rollback is performed by the same Ansible playbook and helper used by the monitoring lifecycle.

## Combined runtime result — PASS (2026-12-18)

Run: `phase44c4a2-runtime-c2c280bde4-20261218`

Application project: `phase44c4a2-vmware-stream-c2c280bde4`

Monitoring project: `phase44c4a2-vmware-monitor-c2c280bde4`

- **PASS — protected targets in one independent Prometheus:** Stream Service OAuth and Rust Agent Bearer scrape targets both reported UP. Agent metrics also returned 401 without the synthetic token and 200 with it.
- **PASS — runtime samples and playback:** an FFmpeg pipeline published through MediaMTX and produced a scraped resource sample. Authorized HLS playback returned the expected 65,536-byte segment; the Stream Service playback metric was scraped.
- **PASS — Grafana Camera Telemetry:** the provisioned dashboard and Prometheus datasource were healthy. The `Application-served HLS traffic` and `FFmpeg resident memory` dashboard queries each returned a data frame.
- **PASS — lifecycle and isolation:** Ansible attached only the expected application containers to the monitoring-only network. Ansible rollback restored the baseline Prometheus configuration and detached all application containers; zero application project members remained.
- **PASS — Prometheus outage and recovery:** authorized HLS playback continued while only the monitoring Prometheus service was stopped. Both scrapes returned UP after Prometheus restarted.
- **PASS — cleanup:** both acceptance projects and their project networks were removed. No volumes were deleted. No iMac, public VPS, production credentials, or operational projects were used.

The sanitized machine-readable evidence, including image digests, check results, query frame counts, segment sizes and cleanup outcome, is [`runtime-evidence.json`](../../acceptance-evidence/phase44c4a2-runtime-c2c280bde4-20261218/runtime-evidence.json). The run used existing local images; no image was rebuilt or pulled.

## Verification accounting

- **PASS — focused helper regression:** six tests in `scripts/tests/test_streaming_monitoring_application_scrapes.py`.
- **PASS — Python syntax:** bytecode compilation for the runner, monitoring helper and focused test module.
- **PASS — Ansible syntax:** monitoring playbook syntax check for the parameterized runtime actions.
- **PASS — whitespace:** `git diff --check`.
- **NOT REPEATED — completed regression suites:** the 111-test Python regression and the separate Stream Service and Rust Agent runtime acceptance were completed before this combined-only task and were not repeated.
- **NOT RUN:** iMac or public VPS deployment; image builds; production credentials or data; full repository regression.
