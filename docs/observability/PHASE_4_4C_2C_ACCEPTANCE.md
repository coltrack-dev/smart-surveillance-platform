# Phase 4.4C.2C acceptance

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
