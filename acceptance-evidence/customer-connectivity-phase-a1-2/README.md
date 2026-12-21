# Customer Connectivity Phase A.1.2 Evidence

This directory contains a bounded lifecycle and local-credential prototype for Phase A.1.2. It is experimental, uses synthetic identities only, and is not product code.

## Scope

- MediaMTX `bluenviron/mediamtx:1.13.1` in a dedicated Compose project, private API, no host port bindings and a unique network.
- Customer Edge VM `192.168.13.135`; a one-shot credential storage script is prepared to generate synthetic values locally.
- Lease/fencing reference model tests in `test_lease_fencing.py`.
- Linux local secret custody using `systemd-creds` and a dedicated systemd service identity. Plaintext is passed to `systemd-creds` over stdin, not command-line arguments or environment variables. Evidence stores only status, permissions and timings.

## Acceptance targets

- Local lease: 90 seconds, renewal every 30 seconds; Agent stops publication at deadline plus no more than 5 seconds of explicitly bounded clock tolerance.
- Authorization outage: new publication fails closed; an active publisher ends by its local lease deadline.
- Revocation: new authorization denied immediately; server-side session reconciliation terminates the active publisher within 5 seconds. A.1.1's single direct-kick result was 1.485 seconds from authorization-state change to client exit and is historical evidence, not this threshold's qualification.
- Reconciliation: poll at 2-second intervals; known expired/revoked sessions converge within 5 seconds; restart recovery re-enumerates and classifies sessions within 15 seconds before admitting new starts.
- Path concurrency: one active publisher per canonical tenant/camera path. Rotation is fenced and serialized; no overlap is required for this qualification.
- Stale/delayed command: session ID, lease generation and Agent session epoch must all match current durable ownership before any kick or local stop is accepted.

## Security boundary

All credentials are synthetic. No production container, database, volume, credential, host firewall or deployment is modified. The test Compose project uses distinct container/network names and no host ports. The first customer VM credential probe was blocked before any mutation because non-interactive sudo was unavailable; no test identity, systemd unit or credential file was created. A self-contained test requiring one manual sudo invocation is prepared as `customer_vm_credential_store_test.py`.

The reconciler belongs to the existing Stream Service and remains operational during Agent Manager outage. During a complete Stream Service outage, a functioning Agent enforces its local deadline; if the Agent is also unavailable, an existing MediaMTX session may persist until service recovery. Recovery reconciliation must classify/remove it within 15 seconds. This combined failure is not fully bounded while both components are down.

## Customer VM credential test command

The first VM run passed credential loading/restart, encryption and diagnostics, but its aggregate reported a cleanup error and its mode-bit checks failed. A follow-up run verified the effective boundary: root-owned ACLs grant the service UID read/traverse, the credential is on a read-only `tmpfs`, service writes are denied, and unrelated `nobody` reads are denied in the live unit mount namespace after root confirms path presence. Supplemental read-only VM inspection proved the transient unit had already unloaded and all test resources were gone. The original FAIL result is preserved with separate supplemental PASS evidence. Initial-start and restart records are separate atomic JSON files; local serialization regressions are in `test_customer_vm_credential_store_evidence.py`.

Copy the script, then run one sudo command interactively. It uses synthetic values and creates a temporary non-login identity and transient systemd unit. The JSON reports whether `/var/lib/systemd/credential.secret` existed before the test or appeared during it. The script never removes this shared system key. Cleanup removes only the random test identity, named transient unit and matching `/var/lib/cc-a12-store-*` directory.

```bash
python3 -B -m unittest discover -s acceptance-evidence/customer-connectivity-phase-a1-2 -p 'test_customer_vm_credential_store_evidence.py' -v
set -euo pipefail
ssh tatarino@192.168.13.135 'test ! -e /tmp/cc-a12-credential-store-test.py'
scp acceptance-evidence/customer-connectivity-phase-a1-2/customer_vm_credential_store_test.py tatarino@192.168.13.135:/tmp/cc-a12-credential-store-test.py
if ssh -tt tatarino@192.168.13.135 'sudo python3 /tmp/cc-a12-credential-store-test.py' | python3 -c 'import json,sys; rows=[x.strip() for x in sys.stdin if x.lstrip().startswith("{")]; result=json.loads(rows[-1]); print(json.dumps(result,sort_keys=True))' > acceptance-evidence/customer-connectivity-phase-a1-2/customer-vm-storage-repeat.json; then test_status=0; else test_status=$?; fi
cat acceptance-evidence/customer-connectivity-phase-a1-2/customer-vm-storage-repeat.json
ssh tatarino@192.168.13.135 'rm /tmp/cc-a12-credential-store-test.py'
test "$test_status" -eq 0
```

The sudo command prompts once for the operator's existing authentication. Do not change sudoers. The repository result file contains only the final sanitized JSON object. The copied test script on the VM is removed after evidence capture.

## Results

MediaMTX runtime results are in `phase-a1-2-runtime-results.json`: 12 real-session checks passed, with no failures or blocked checks. Customer VM security checks passed in `customer-vm-storage-results.json`; its original aggregate remains FAIL because cleanup tried to stop a transient unit a second time after it had unloaded. `customer-vm-cleanup-supplemental.json` records read-only final-state verification: the unit was not-found/inactive, no matching process or service identity remained, and runtime/credential/encrypted test paths were absent. The host system credential key existed before the test and remains. Phase A.1.2 is accepted; Phase A.2 performance and network qualification is next. Do not place plaintext credentials, private keys or raw secret-bearing logs in this directory.
