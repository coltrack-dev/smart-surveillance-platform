# Phase 4.4C.2C acceptance

The retained run below documents an earlier dirty-tree attempt and is historical. It is not evidence for the integrated release candidate. The one full-chain run on the release worktree candidate is recorded at the end of this document.

## Full-chain run and targeted follow-up

Retained isolated project `phase44c2c-full-chain-1236519` completed the full-chain assertions preceding the client-disconnect assertion: 30 checks passed. The original run stopped at the disconnect assertion. Nginx had written a successful `200` access event for the large segment with `body_bytes_sent=65177` and an empty `$request_completion`. The harness discarded it because its matcher required more than 65,536 bytes. This was a harness threshold defect; the event existed and represented a partial client-aborted response.

The corrected harness is [`scripts/phase44c2c-full-chain-acceptance.py`](../../scripts/phase44c2c-full-chain-acceptance.py). It reads a small response prefix and terminates the TCP connection with RST, matches the exact URI/status/trusted tenant-camera event, and accepts any positive byte count below the full response size. The fixture remains below the Stream Service media-segment limit. Test-stage and method/path output is recorded before requests; failure diagnostics retain the stage and last request without its query string.

Subsequent targeted verification reused the retained project and did not repeat the 30 preceding checks:

- Disconnect: HTTP 200; client read 1,024 bytes; Nginx recorded 91,801 bytes for a 4,194,304-byte response. This is a partial body. `$request_completion` is empty for the aborted transfer.
- Counter policy: the attributed successful Nginx `body_bytes_sent` sum was 353,950 bytes; Prometheus `streaming_playback_delivery_bytes_total` was also 353,950. Partial disconnect bytes are counted as observed at the final edge.
- Collector failure: with only the project-scoped edge collector stopped, authenticated playback returned HTTP 200 with 65,536 bytes. The collector was restarted afterward.
- Collector recovery: `/healthz` returned HTTP 200, Docker reported `healthy` after the acceptance healthcheck timeout was raised from 3 to 10 seconds, and the Prometheus `edge-delivery` target reported `up` with no scrape error.

Sanitized measurements are in [`phase44c2c-full-chain.json`](../../acceptance-evidence/phase44c2c-runtime-20261218/phase44c2c-full-chain.json). No tenant/camera identifiers, grants, credentials, query strings, or client addresses are included.

## Remaining runtime scope

Customer-ingress collector installation and runtime integration remain pending. Public External Gateway collector installation, scraping, and runtime integration also remain pending. No production deployment or iMac was changed. Edge delivery bytes are response-body accounting, not TCP/TLS framing or billing evidence.

## Integrated release candidate — 2026-12-18

The version-controlled harness `scripts/phase44c2c-full-chain-acceptance.py` ran once from the dedicated worktree based on `895b538`. The harness resolved repository paths relative to itself and used the Stream Service image built from that worktree, `sha256:ae05fab88c36e0a727282a379e7d78f0d3135ca48d360265c2d81135fb9231b7`.

- **PASS — full chain:** all 40 reported checks passed in isolated project `phase44c2c-full-chain-1623386`. Two Stream Service replicas, Camera Gateway, final Nginx edge, collector, PostgreSQL, Redis, Prometheus and Grafana exercised real playback grants and synthetic data.
- **PASS — attribution and boundary:** spoofed request attribution did not replace persisted tenant/camera response attribution; invalid/cross-tenant requests remained unattributed; direct Camera Gateway playback preserved trusted response headers; internal proxy traffic did not create edge-byte samples; the browser did not receive internal attribution headers.
- **PASS — delivery and operations:** application and edge byte counters matched their respective known bodies; a client RST recorded a partial body; playback succeeded while the collector was stopped; collector recovery and authenticated Prometheus targets passed; Grafana datasource and dashboard queries passed.
- **PASS — isolation and cleanup:** only the uniquely named acceptance project was used; its containers and network were cleaned. No volume was deleted, and no iMac or public VPS was changed.
- **PENDING:** customer-ingress collector installation and public External Gateway activation/runtime acceptance are separate follow-up work.

The harness wrote sanitized evidence under `/tmp/phase44c2c-full-chain-1623386/runtime-evidence.json`. It was inspected for the pass summary and is not committed as local data.
