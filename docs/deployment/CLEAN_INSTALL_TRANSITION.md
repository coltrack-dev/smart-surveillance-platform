# Clean Installation Transition

## Strategy

Create the target release as a separate Compose project with dedicated PostgreSQL databases, a new empty Kafka journal and offsets, separate MediaMTX/Agent runtime and HLS volumes, independent networks and non-conflicting host ports. Import validated user/application data into the new databases using the versioned application export/import contract. Keep the accepted known-good baseline untouched until a controlled cutover decision.

The rejected v3.8.0-local.8 candidate is not an in-place upgrade target. Do not use it to infer forward schema compatibility. Select a separately validated target release whose artifacts, manifest, image identities, schema inventory, player build configuration and Keycloak version pass independent release gates.

## Isolation requirements

- Choose a unique Compose project name and explicit project-scoped volume names. Verify actual Docker resource labels before every action.
- New PostgreSQL resources for application and Keycloak; no mounting or attaching existing database volumes.
- New Kafka KRaft data volume, cluster identity and group offsets; do not point it at the old broker or re-use old volumes.
- New MediaMTX configuration/runtime, Agent state, Stream Service HLS volume and Redis instance. No shared socket, state directory or network aliases with baseline.
- Dedicated Docker networks; no overlap with baseline subnets. Publish only unique localhost/rehearsal ports until cutover.
- Pin all target images by digest and verify bundle checksums, provenance and player configuration independently. Do not rebuild candidate images as part of acceptance unless that is an explicit release qualification task.
- Keep credentials in isolated protected secret files/vault entries. Use synthetic identities/data for rehearsal. Ensure Gateway certificates, cookie domains, OIDC URLs and external callback URLs cannot accidentally route test traffic to production.
- Monitoring must target only the new project's endpoints and use a separate TSDB/Grafana volume if history is needed.

## Transition stages and gates

1. **Qualify target:** version ordering and release identity are resolved; checksums, all image digests, schemas, Keycloak compatibility and player artifacts validate. Exclude v3.8.0-local.8 from in-place rollout.
2. **Inventory and protect:** take consistent, encrypted logical backups of both application and Keycloak DBs, key custody record, Gateway/Agent trust inventory, object-storage inventory and Kafka topic/group/DLT report. This is evidence/recovery, not table-copy migration.
3. **Build isolated target:** start only target databases, identity provider, broker and non-conflicting control-plane services with independent networks, ports and new volumes. Do not start Camera pollers/ingest workers that can contact live cameras.
4. **Initialize target:** run target-release schema creation and bootstrap configuration. Validate empty Kafka topics and security ACLs. No production migration is performed in this architecture investigation.
5. **Dry-run import:** export a protected, versioned source package, validate closure and key availability, then import into target. Reconcile record counts and ownership. Rehearse failure/resume and restore from scratch.
6. **Shadow acceptance:** use synthetic cameras, synthetic Gateway/Agent certificates and test identities. Prove auth, private HLS, tenant boundary rejection, credential decrypt, Kafka-empty synchronization and no duplicate ingest. Never connect new workers to live cameras during shadow tests.
7. **Pre-cutover quiesce:** schedule downtime/maintenance; fence Gateway triggers, old Stream Manager, Agent, schedulers and inference workers. Stop or isolate old producers/consumers at the documented boundary. Drain and disposition Kafka/DLT and pending recording/analytics operations.
8. **Final delta:** export changes after the rehearsal snapshot while writes are frozen. Import and reconcile into target. Validate all counts and keys, and confirm source remains intact.
9. **Switch traffic:** atomically change routing/DNS/Gateway upstream and identity callbacks only after old worker fencing. Start one target owner and one controlled camera canary, then expand by explicit approval gates. Confirm new Kafka state, Agent registration and stream snapshots.
10. **Observe and decide:** validate acceptance scenarios, record source/target consistency and monitor errors. Keep old installation, broker, volumes and encrypted backups isolated and unchanged through the rollback window.

## Duplicate-processing and ownership controls

A separate Compose project alone does not prevent duplicate camera processing. StreamManager uses a PostgreSQL advisory lock scoped to its database; a second installation with a separate database obtains an independent lock. Before target ingestion, stop/fence old Stream Manager and Agent pipelines or introduce a cross-installation fencing token/central ownership registry enforced by the Gateway/Agent. Do not rely on Kafka consumer groups or advisory locks in separate databases for mutual exclusion.

During shadow testing, block target routes to real camera networks and use synthetic sources. During cutover, prove old process/pipeline ownership is terminated before enabling target auto-start/broadcast lease reconciliation. Audit active publishers by Camera ID/path and reject a second owner.

## Rollback and data consistency

Before traffic switch, rollback is routing the untouched baseline back into service; discard or quarantine target-only synthetic/test data. If production changes have been accepted by target after switch, simple routing rollback may lose writes or duplicate them when old processes resume. Define a post-cutover consistency plan before the switch: freeze writes, export target delta, map/apply supported reverse data changes or declare a forward-fix-only window. Never restore a stale database snapshot over newer accepted user data.

Rollback requires old secrets/certificates, baseline images, volumes and external object state to remain available. It must also reconcile any new Gateway/Agent certificates and avoid two active installations. Retire old resources only in a separate approved decommission task after data consistency sign-off.

## Current status

The 2026-12-19 release acceptance report recovered and preserved the isolated v4.2.6-demo.1 baseline. Candidate v3.8.0-local.8 remains blocked by lower semantic version and missing player-build-config.env; no upgrade/rollback was attempted. No clean target installation has yet been created. The current work provides an architectural design only.
