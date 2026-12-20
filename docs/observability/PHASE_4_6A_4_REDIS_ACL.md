# Phase 4.6A.4 — Playback delivery Redis ACL

## Production diagnosis

The active Redis container on iMac18-2 is configured with `--aclfile /run/secrets/streaming-redis-acl-file`. Docker mounts the persistent host file `/opt/smart-surveillance/streaming-v4.2.6-demo.1/config/redis-users.acl` read-only into that path. The file currently contains two principals. The `default` application principal's password hash matches the current application password; no credential mismatch or rotation is involved.

The production `default` principal currently has only `~streaming:playback:rate:v1:*` and the rate-limiter command grants `+eval +evalsha +time +hmget +hset +pexpire +ping`. A read-only `HGETALL` probe under that principal returns `NOPERM`. The existing ACL generator already includes `~streaming:playback:telemetry:v1:*` and the tracker commands, so its intended policy is correct.

The upgrade missed that policy because the initial customer environment generator creates the ACL with `write_once`, and exits early when the protected environment already exists to preserve credentials. The ordinary release deployment did not invoke the ACL generator or reconcile the existing persistent ACL file. Production also had two different ACL files: the v4.4 release env referenced a 461-byte protected-config ACL that already had telemetry grants, while the running Redis container mounted the older 391-byte file at `/opt/smart-surveillance/streaming-v4.2.6-demo.1/config/redis-users.acl`. Updating only the env-referenced file would not change runtime permissions.

## Prepared change

The existing application principal `default` receives only:

- Key pattern: `~streaming:playback:telemetry:v1:*`
- Commands: `+hexists +hlen +hgetall +hdel +del`

The current rate-limit namespace and commands remain intact. The existing app password hash, `streaming_metrics` principal, its permissions, and every other Redis namespace remain unchanged. The updater fails closed if the app hash does not match the protected current password, the expected rate-limit grants are absent, or another key namespace/command set is present.

The updated helper backs up the existing ACL to a new mode-0600 file before mutation and writes the ACL into its existing inode because the single-file bind mount must continue to reference the updated file. It accepts the exact ACL path inspected from the running Redis container. The standard release playbook now inspects that mounted path and passes it to the helper before dependency startup, performs a read-only telemetry `HGETALL` probe, restarts only Redis if the running ACL still returns `NOPERM`, waits for Redis health, and repeats the probe. Redis startup continues to load the persistent host ACL through `--aclfile`.

## Operational impact and rollback

Redis has both RDB and AOF disabled. The approved Redis-only restart cleared ephemeral in-memory keys, including rate-limit state. No volume was deleted and no key deletion command ran. Application and monitoring services were not restarted. Redis returned healthy and the app principal's telemetry `HGETALL` probe succeeded after startup.

If Redis does not become healthy or the permission probe still fails, restore the protected pre-upgrade ACL backup and restart only Redis. This returns the limiter to its previous runtime ACL; delivery telemetry remains fail-open/unavailable until the scoped permission update is reapplied. Do not rotate credentials, flush Redis, delete keys manually, or replace volumes.

## Backup and applied status

The exact pre-change ACL backup is stored on iMac at `/opt/smart-surveillance/streaming-v4.2.6-demo.1/config/redis-users.acl.pre-phase46a4-20261220`, owner `root:root`, mode `0600`. The helper also created `/opt/smart-surveillance/streaming-v4.2.6-demo.1/config/redis-users.acl.pre-apply-20261220` immediately before mutation, also `root:root` mode `0600`. Both contain password hashes and are excluded from Git; sanitized checksums are recorded in `diagnostics.json`.

The production file contains only the exact grants above. The app password hash, rate-limit grants and `streaming_metrics` principal are unchanged. File mode remained `0444` and its inode remained unchanged, preserving the Docker bind mount. Runtime HGETALL succeeded after restarting only Redis.

Manual browser acceptance confirmed `Authorized playback sessions = 2`, `Recent media delivery sessions = 1`, and `Playback telemetry health = Healthy`. At 2026-12-20 06:50:41 UTC, the Grafana datasource proxy independently returned active-delivery gauge `1`, authorized sessions `2`, and positive successful segment byte rate; Redis tracker hash length was `1`. At 06:52:02 UTC (81 seconds later), both tracker hash length and Grafana gauge were `0`. At 06:52:54 UTC (133 seconds after the initial observation), both remained `0`, segment byte rate was `0`, authorized sessions were `1`, and telemetry failure increase over five minutes was `0`. This exceeds the configured 90-second inactivity TTL plus refresh/scrape allowance. No restart was performed during this expiry check.

The existing smoke token was not refreshed or rotated. The focused Java regression confirmed fail-open playback behavior when a synthetic tracker exception occurs. No production telemetry failure was injected.

## Focused checks

`scripts.tests.test_generate_streaming_redis_acl` covers fresh generation, existing-ACL update, exact scope, password-hash preservation, monitoring-principal preservation, backup creation, container-bound ACL override, in-place inode preservation, idempotency, fail-closed cases, CLI argument order, and release-playbook ordering. The focused Java fail-open test `BroadcastPlaybackDeliveryTelemetryTest.playlistPollingDoesNotActivateDeliveryAndSuccessfulSegmentRetriesCountApplicationBytes` passed with one executed test case: a synthetic tracker exception did not fail successful HLS segment delivery, and playlist polling alone did not activate delivery. Manual browser playback and inactivity expiry acceptance passed.
