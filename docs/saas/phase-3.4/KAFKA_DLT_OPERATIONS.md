# Streaming Kafka retry and DLT operations

## Scope and ownership

This runbook covers only the lifecycle/status consumers in Camera, Stream and WebSocket Service:

| Source topic | Consumer owner / group | DLT topic |
|---|---|---|
| `camera.events` | Stream Service / `stream-service` | `camera.events.DLT` |
| `stream.events` | Camera Service / `camera-service` | `stream.events.DLT` |
| `camera.websocket.events` | WebSocket Service / `websocket-service-camera` | `camera.websocket.events.DLT` |
| `stream.websocket.events` | WebSocket Service / `websocket-service-stream` | `stream.websocket.events.DLT` |

Each source consumer uses the existing bounded policy: one initial delivery, then three retries at one-second intervals, followed by same-partition DLT publication. Topic names are explicitly allowlisted in `StreamingKafkaRetryPolicy`; unrelated Search, Analytics, Recording and other topics do not inherit this policy. The C.4 `stream.events` retry/DLT evidence is reused; F.2 runtime evidence covers the changed handler wiring and replay path.

The service owning a source consumer owns its corresponding DLT triage, payload privacy, retention monitoring and replay authorization. Platform Kafka operators own topic configuration, ACLs, capacity, broker health and retention enforcement. Access to DLT topics and replay credentials should be restricted to the owning service and a small on-call operator group. DLT payloads retain the original event and tenant metadata and can contain sensitive resource metadata.

## Retention and alerts

Configure each Streaming DLT topic with a **30-day retention** (`retention.ms=2592000000`) and sufficient capacity for the service's incident response window. Verify the effective topic configuration after provisioning and alert if it differs. Do not change the broker-wide retention setting to implement this policy because it affects unrelated topics. The preview base still auto-creates topics; the production overlay disables auto-creation and `scripts/streaming-kafka-provision.sh` creates the five Streaming source topics, four DLT topics, per-DLT retention and the scoped ACLs before application services start. This is prepared and isolated-accepted, but must be applied and verified on the production host.

Alert the owning service on every DLT record (or a nonzero DLT append rate), retry exhaustion, oldest-record age approaching 30 days, DLT consumer/triage lag, and storage approaching broker limits. Page when a DLT record is not acknowledged by an owner within the service's incident-response objective. Alert if replay publishes a record that returns to a DLT; the replay-attempt header is bounded at three.

## Triage and replay

1. The consumer owner records the DLT topic, partition and offset and opens an incident/change ticket. Inspect the sanitized exception class and headers; never copy a raw payload, URL userinfo, token or credential into a ticket.
2. Correct the underlying cause first and verify normal source-topic processing has recovered. Confirm tenant ownership and whether the event is stale relative to authoritative resource state.
3. A host operator authorized in the protected OS-user allowlist runs the local `:common:common-kafka:streamingDltReplay` Gradle task with the exact DLT topic, partition, offset, expected event ID, operator identity and ticket ID. The command is not an application or Gateway endpoint. The audit journal must be on a protected, persistent, single-operator-host directory; the task rejects group/world-writable directories and files.
4. The command validates the DLT origin headers, event identity, tenant UUID, resource/key match, schema metadata, allowed source topic, and replay count. It republishes the original bytes and business headers to the original source topic/partition so the ordinary consumer performs the same tenant and lifecycle checks. DLT transport headers are removed; a bounded replay count/source coordinate is added.
5. Verify the consumer group offset, resulting resource state and absence of a new DLT record for the replayed event. `PUBLISHED` means the broker acknowledged the source-topic write; it is not a receipt that business processing completed.

The local audit journal is append-only through the command, file-locked during use, payload-free and keyed by DLT topic/partition/offset. An already attempted coordinate is refused, including an indeterminate send result, which requires manual operator review. A repeated replay coordinate cannot be used to generate another source record accidentally. Do not reset or replace the audit journal as a retry mechanism. If a replay re-enters DLT, triage the new DLT coordinate; the preserved replay counter enforces the maximum attempt count.

## Guarantees and limitations

The replay utility preserves event ID and tenant metadata and invokes ordinary consumers. It does not bypass persisted-owner checks, timestamp watermarks, or existing command idempotency. Camera state mutations are duplicate/stale safe through the F.1 monotonic watermark; Stream Manager reconciliation reuses Camera-keyed command/lease identities. WebSocket snapshots and downstream notifications remain at-least-once and may repeat. This is not end-to-end exactly-once processing.

Replay authorization uses the local OS process identity plus an OS-protected allowlist and a local audit journal. It assumes the designated host/operator, its filesystem administrators and Kafka administrators are trusted. PLAINTEXT Kafka and Docker administrators are not cryptographically isolated by this utility. A single-host audit journal does not coordinate multiple replay hosts; designate one replay host and protect its state backup. The tool does not expose a public endpoint or administrative UI.

## Rollback

To stop replay operations, remove operator access to the local allowlist and stop the operator task. Keep the audit journal and DLT records. Do not delete source/DLT topics or clear consumer offsets as rollback. Handler configuration can be rolled back with the application release, but doing so does not remove DLT data or change already committed offsets; replay and recovery must be explicitly reconciled with the service owner.

## Acceptance status (2026-12-02)

The F.2 isolated Kafka 3.9.1 runtime checks passed retry exhaustion/DLT routing, authorized replay after recovery, unauthorized and duplicate replay rejection, stale replay suppression, subsequent valid processing, and physical Camera consumer-restart redelivery. Sanitized evidence and earlier failed harness attempts are retained at `acceptance-evidence/phase34f2-20261202/evidence.jsonl`. Production broker ACLs, 30-day per-topic retention and alert rules remain deployment requirements and were not applied to the maintained broker.
