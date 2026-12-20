# Kafka Reset Feasibility

## Decision

A new installation may use a completely empty Kafka journal and new consumer offsets only after source-of-truth data has been imported, old producers/consumers are fenced at cutover, and missing state is reconstructed from PostgreSQL and live camera/Agent observations. Kafka is transport, not the canonical store, but carries commands and transition notices that may not yet have been applied. There is no transactional outbox in reviewed Java/Python/Rust producer paths. A reset during active processing can lose work.

Do not reset or delete the accepted broker, topics, offsets, messages, DLTs or volumes as part of this investigation.

## Topic-by-topic assessment

| Topic | Producers -> consumers / groups | Meaning and persistence | Empty-start assessment |
|---|---|---|---|
| camera.events | Camera Service -> Stream Service (stream-service), Search Service (search-service) | CameraRegisteredEvent, CameraUpdatedEvent, CameraDeletedEvent, CameraStatusChangedEvent. Camera PostgreSQL is authority. Registration/update may trigger auto-start; delete triggers stream cleanup. Payload may contain credential-bearing RTSP URL. No universal dedupe/outbox. | Safe only after import and full Camera-to-Stream/Search reconciliation. A discarded unprocessed delete/update could leave stale work or a running old pipeline. Do not replay archived payloads containing secrets without triage. |
| camera.heartbeat | Camera Service -> Search Service and configured listeners | CameraHeartbeatEvent; ephemeral liveness observation; Camera DB status may be stale. | Safe to start empty; mark observations stale and perform fresh probes/heartbeats. |
| stream.events | Stream Manager -> Camera Service (camera-service), WebSocket Service (websocket-service-stream), Recording Service (recording-service) | StreamStartedEvent, StreamStoppedEvent, StreamFailedEvent, StreamReconnectingEvent and StreamRecoveredEvent. Current active stream state is runtime. Recording consumes stop/failure for session handling; stream-start is informational/manual recording remains manual. | Safe after old streams are stopped/fenced and Camera/Recording/WebSocket state is reconciled. Unprocessed stop/failure events may affect recording lifecycle; reconcile recordings before discarding. |
| camera.websocket.events | Camera Status Service -> WebSocket Service (websocket-service-camera) | CameraStatusEventWs; transient status fan-out; durable Camera row remains owner. | Safe; clients should subscribe after connection and use an authoritative snapshot or status refresh. No persistent socket backlog is needed. |
| stream.websocket.events | Stream WebSocket publisher -> WebSocket Service (websocket-service-stream) | StreamEventWs; transient stream fan-out. | Safe; reconnect clients and publish current snapshot/status after stream reconciliation. |
| analytics.jobs | Analytics Control Service -> external inference worker | AnalyticsJob command. Job rows persist in Analytics DB. Pending jobs are business operations, not disposable notifications. Retry/DLQ semantics in worker are not established by reviewed code. | Empty only after classifying pending job rows and coordinating workers. Resume selected jobs by explicit command after import; do not replay old Kafka payloads blindly. |
| analytics.events | Inference worker -> Analytics Event Consumer (analytics-service) | AnalyticsEvent facts are persisted by event ID (saveIfAbsent) after delivery; messages not yet consumed may be the only copy. | Not safe to discard while unconsumed events exist unless producer can re-emit or there is a verified durable worker spool/export. Current source does not establish such a spool. Drain or export/triage before cutover. |
| analytics.job-status | Inference worker -> Analytics Control Service (analytics-service-control) | AnalyticsJobStatusEvent transitions update durable job rows; latest durable status is PostgreSQL after consumption. | Empty only after workers stop and job rows are reconciled. RUNNING states without final event must be marked interrupted/retryable under explicit policy. |
| analytics.worker-heartbeat | Inference worker -> Analytics Control Service (analytics-service-control) | AnalyticsWorkerHeartbeatEvent; volatile worker inventory/heartbeat persisted as cache-like DB rows. | Safe empty; worker rows become stale and are repopulated by new heartbeats. |
| recording.events | Recording Service publishes RecordingReadyEvent; source contract also defines RecordingStartedEvent but no active producer was found; reviewed source found no matching listener | Notification contract, not catalog authority. Recording metadata and bytes are in PostgreSQL/object storage. | Likely safe after recording catalog/object consistency is verified; no consumer found in reviewed code. Provisioning/runtime use must be checked if optional services/plugins are enabled. |
| motion.events, notification.events | Topic constants only in reviewed scan; no active producer/listener found | Contract/ownership not established by current source inventory. | Do not assume safe if deployment adds external producers/consumers. Confirm deployment-specific wiring and topic ACLs before recreation. |
| *.DLT | DLT publication by configured lifecycle consumers; Search has safe camera.events.DLT logging listener | Original payloads retained for operator triage; can contain credentials, URLs, tenant/resource details. DLT replay workflow is audited and at-least-once. | Inventory every DLT record and disposition before old broker retirement. Do not automatically migrate/replay DLTs; preserve restricted evidence or resolve each item. |

The lifecycle DLT mapping and bounded retry policy are documented in docs/saas/phase-3.4/KAFKA_DLT_OPERATIONS.md: one initial attempt plus three one-second retries, then same-partition DLT for allowlisted lifecycle topics. This is at-least-once, not exactly-once. Documented DLT retention is 30 days. Retry/DLT behaviors outside that allowlist are not equivalent.

## Offset and replay behavior

- Stream Service and Search configure auto-offset-reset=earliest; with fresh groups and empty topics this waits for the first future event. It does not reconstruct prior state.
- WebSocket Service configures latest; it is live fan-out and has no historical replay.
- Recording configures earliest; a new group may consume old stream.events when the topic is populated, but an empty topic has no old work.
- Analytics configures earliest for analytics.events; an empty topic cannot recover events lost with the old broker.
- Other listeners use configured group IDs/defaults; inspect the target release configuration before activation. New group IDs do not clone old offsets.
- Provisioning scripts create Streaming lifecycle topics/DLTs only. Optional Analytics/Recording topics and ACLs need explicit provisioning when those services are enabled.

## Safe recreation conditions

All conditions are required:

1. A quiesce window stops all old application producers, inference workers and Gateway-triggered stream operations; no old worker can publish after cutover begins.
2. Retain the old broker intact and read-only for forensic/export comparison until acceptance completes; do not use it as the new broker.
3. For each source topic and DLT, capture topic configuration, partition count, consumer group offsets/lag, and disposition remaining records. Drain, export as protected evidence, explicitly discard by owner decision, or convert to a database command; do not silently drop.
4. Resolve pending analytics jobs and recording state; verify no in-flight event is the sole record of an authoritative result or required action.
5. Import authoritative database and identity state first, then provision topic set, partitioning, ACLs, retention, service principals and group IDs from the target release. Set offsets intentionally; do not copy old offsets onto empty topics.
6. Reconcile camera registrations, status, stream demand, leases, active streams, Agent trust/registration, recording and analytics state before enabling all producers/consumers.
7. Require repeat-safe initial synchronization, stable resource IDs, tenant ownership validation, and an operator-visible reconciliation report.
8. Enforce exactly one active Stream Manager/Agent owner for each live installation during transition. Independent PostgreSQL advisory locks do not fence one another.
9. Keep old broker data, DLTs, old Compose project and rollback image set intact until post-cutover consistency and rollback gates pass.

## Reconciliation gaps

- StreamManager.reconcileLeases() reconciles enabled Broadcast leases and existing leases, but does not scan all Cameras to create missing autoStart=true leases. Empty Kafka plus absent imported lease rows can miss auto-start intent.
- Camera status/heartbeat should be considered stale on import. CameraStatusScheduler.checkStatus() is not currently scheduled (the scheduled annotation is commented in reviewed source); deterministic initial probe/resync is missing.
- WebSocket state is live-only and needs an initial snapshot/current-state publication path after clients reconnect.
- External Agent registration is certificate/installation-bound and must be validated against Gateway Admin mapping; Kafka replay does not establish Agent identity.
- Analytics worker heartbeat is recreated by worker startup, while pending job transitions require explicit reconciliation.

## Source references

docs/saas/phase-3.4/KAFKA_EVENT_INVENTORY.md; docs/saas/phase-3.4/KAFKA_DLT_OPERATIONS.md; common/common-kafka/src/main/java/com/coltrack/kafka/KafkaTopics.java; Camera/Stream/WebSocket/Analytics/Recording producer and listener packages; scripts/streaming-kafka-provision.sh; scripts/streaming-kafka-provision-efficient.sh; service application.yml/application.yaml Kafka settings.
