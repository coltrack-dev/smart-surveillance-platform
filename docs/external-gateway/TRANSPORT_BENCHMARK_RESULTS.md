# Transport benchmark results

## Status: benchmark NOT RUN; functional slice validated

The workspace contains a working WebSocket byte-stream adapter and a minimal Yamux request/response integration test over a real loopback WebSocket. `cargo test --locked` passed five adapter tests and one Yamux exchange. This is functional evidence only. There are no measured throughput, latency, CPU, RSS, peak memory, fairness, reconnect, cancellation, or slow-consumer benchmark results. No values below are inferred or estimated.

| Workload | WebSocket + Yamux | HTTP/2 reverse tunnel | TLS included? |
|---|---:|---:|---|
| 1/10/20/50 concurrent streams | NOT RUN | NOT RUN | N/A |
| 100 stream stress | NOT RUN | NOT RUN | N/A |
| 2/4 Mbps synthetic streams, aggregate 80 Mbps | NOT RUN | NOT RUN | N/A |
| Mixed control/media and slow consumer | NOT RUN | NOT RUN | N/A |
| CPU / RSS / peak RSS | NOT RUN | NOT RUN | N/A |
| reconnect / cancellation latency | NOT RUN | NOT RUN | N/A |

Environment available when inspected: 25 GiB host memory, 17 GiB available memory, 4 GiB swap, 85 GiB free disk. These are host observations, not benchmark consumption measurements. No camera, MediaMTX, database, Kafka or Keycloak was contacted. No containers were started or modified.

Reproduce the functional checks with `cargo test --locked --test ws_stream`, `cargo test --locked --test yamux_basic -- --nocapture`, and `cargo test --locked` from `experiments/external-gateway-transport/`. These bind loopback ports and may require permission outside a restrictive sandbox. Benchmark reproduction remains unavailable until the shared harness exists. Loopback functional results do not qualify public-network capacity.
