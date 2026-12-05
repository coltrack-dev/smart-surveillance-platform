# Phase 3.4A — Async and Media Isolation Architecture Audit

> **Current phase status:** Phase 3.4B–F.4 and overall Phase 3.4 are PASS/CLOSED for documented mandatory criteria. This file preserves the original 3.4A read-only audit; its early “open” conclusions and scope summaries are historical. The current physical iMac staging release uses scoped MediaMTX HTTP authentication; the separate VMware maintained deployment was not switched. See [acceptance criteria](ACCEPTANCE_CRITERIA.md), [media credential rollout](../phase-3.7/SCOPED_MEDIA_AUTH_ROLLOUT.md), and the [Phase 3 roadmap](../PHASE_3_ROADMAP.md).

**Phase 3.4A audit complete. Phase 3.4B and its current-source AUTH-01—09 runtime matrix pass; overall B closure remains open. Phase 3.4C implementation/focused tests are complete; C.3 ENV-01—10, C.4 KAFKA-01—10 and C.5 WS-01—03 pass.** C.4 verified application Kafka processing, compatibility and DLT behavior. C.5 verified real tenant-specific WebSocket delivery, forged-claim rejection, headerless routing and redaction; it added a restricted persisted-owner lookup for the WebSocket runtime role. Phase 3.4B/C overall and Phase 3.4 remain open. Streaming remains private. Detailed evidence is in the acceptance criteria, runtime harness and test inventory. The original 3.4A audit below records its read-only baseline; later phase status and evidence are tracked in the implementation plan, acceptance criteria and test inventory.

## Scope and method

Reviewed the repository instructions, Phase 3 roadmap, security boundaries, identity/data/quota architecture, test inventory, demo and Streaming Compose definitions, MediaMTX configs, Stream and Camera Services, WebSocket and Identity Services, Rust ingest agent, shared event contracts, Kafka configuration and relevant consumers/producers. No tests, migrations, containers, databases or runtime services were used. Untracked user data observed in the worktree was left untouched.

## Status vocabulary

- **Implemented**: present in the reviewed committed source/configuration.
- **Previously verified**: recorded PASS in existing phase reports/test inventory; not rerun in this audit.
- **Unverified**: source suggests behavior, but no current focused evidence establishes it end-to-end.
- **Confirmed defect/gap**: source directly demonstrates a security or reliability deficiency.
- **Proposed**: recommended future work, not implemented.

## Key conclusions

- Stream Service derives the MediaMTX path and HLS URL from Camera UUID only. Streaming's current MediaMTX regex authorizes every UUID-shaped path to shared publish and read principals; it is not tenant-aware. API and protected HLS authorization mitigate ordinary user access, but the media namespace/credential boundary itself does not encode tenant ownership.
- StreamManager is synchronized and keyed by Camera UUID, keeps one active worker/session per camera in a process, and consumer leases share it. The Rust manager separately allows one pipeline per Camera UUID in that agent process. This supports one pipeline per camera under the tested/normal single-instance assumptions; cross-replica fencing and restart races are not proven.
- The Phase 3.4A audit found that an absent token disabled Rust agent auth. Phase 3.4B changes the default to required and retains unauthenticated compatibility only under explicit `AGENT_AUTH_MODE=legacy`; C2 passed the current-source AUTH-01—09 runtime matrix and traced C1's contrary startup log to an image built before the auth change. Full evidence and remaining B closure criteria are tracked in `docs/TEST_INVENTORY.md` and `ACCEPTANCE_CRITERIA.md`.
- Camera deletion handling in Streaming looks up persisted Camera ownership. Phase 3.4C adds v1 Kafka headers to the agreed Camera/Stream lifecycle and status fanout path; claims are compared with persisted owner. Other event families remain outside scope and retain their prior inconsistency.
- Shared Kafka error handling retries three times with a fixed one-second backoff and publishes to `<topic>.DLT`; this is not a uniform, operationally evidenced retry/DLQ policy, and topic provisioning/monitoring/retention are not established by these source findings.

## Documents

- [Media plane audit](MEDIA_PLANE_AUDIT.md)
- [Ingest Agent security audit](INGEST_AGENT_SECURITY_AUDIT.md)
- [Kafka event inventory](KAFKA_EVENT_INVENTORY.md)
- [Security risk register](SECURITY_RISK_REGISTER.md)
- [Target architecture](TARGET_ARCHITECTURE.md)
- [Implementation plan](IMPLEMENTATION_PLAN.md)
- [Acceptance criteria](ACCEPTANCE_CRITERIA.md)
- [Runtime acceptance harness](RUNTIME_ACCEPTANCE_HARNESS.md)

## Baselines and constraints

The demo deployment remains the legacy Surveillance compatibility baseline; the Streaming deployment is separate and private. Preserve Camera, Stream and Broadcast models, shared StreamManager leases, viewer quotas, PUBLIC/PRIVATE playback and legacy Surveillance behavior. No Kubernetes, Redis, broker replacement or media-orchestration service is proposed. See [Phase 3 roadmap](../PHASE_3_ROADMAP.md), [security boundaries](../SECURITY_BOUNDARIES.md), [identity architecture](../IDENTITY_ARCHITECTURE.md), [tenant data model](../TENANT_DATA_MODEL.md), [usage quotas](../USAGE_QUOTAS.md) and [test inventory](../../TEST_INVENTORY.md).
