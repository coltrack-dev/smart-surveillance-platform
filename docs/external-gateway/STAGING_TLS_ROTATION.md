# Staging TLS certificate rotation

The normal External Gateway installer is intentionally non-rotating: if both TLS key files exist, it preserves them; if only one exists, it stops for operator recovery. Use this runbook only for a scheduled staging rotation. It does not issue production certificates.

## Preconditions

1. Select a unique rotation label containing only letters, digits, and hyphens. Confirm the current Gateway and browser certificate files and the installed Gateway image before proceeding.
2. Preserve the current four runtime files (`gateway.key`, `gateway.crt`, `browser.key`, and `browser.crt`) under a new mode-0700 directory below `operator/tls-backups/`. Use the accepted `gateway-admin` image as UID/GID 10001 to read and copy the files; do not print key contents.
3. Generate the replacement Gateway and browser key/certificate pairs into a separate, new operator directory with the accepted `gateway-admin` image. Use the existing staging hostnames from the inventory as DNS SANs, `serverAuth` EKU, and a 365-day maximum. Never generate replacements directly over the active paths.
4. Inspect the new public certificates and confirm the SANs and validity before applying them. Set replacement keys to owner `10001:10001`, mode `0400`; public certificates to `10001:10001`, mode `0444`.

## Apply and verify

1. Copy each replacement pair to a temporary filename in its corresponding runtime directory, then rename into the active file paths. The Gateway process keeps its loaded in-memory identity until restarted.
2. Run the maintained Gateway installer with the same release and inventory inputs. It validates Compose and Nginx configuration without pulling images. Restart only the `phase426b-vmware-gateway` Gateway service after validation.
3. Copy the new public `gateway.crt` to the iMac Agent trust path and restart only the dedicated phase426b Agent when that Agent has passed its tunnel checks. The browser client must likewise trust the new browser certificate before browser TLS verification can pass.
4. Verify the private listener, certificate hostname, runtime UID/GID, private-key modes, and authenticated Agent tunnel. Retain the previous pair in the protected backup until the new identity is accepted.

## Rollback

Restore the four saved files from the selected backup using a temporary filename and rename into place, restore the required UID/GID and modes, restore the previous Gateway certificate as the iMac Agent trust input, then restart only the phase426b Gateway. Verify the old identity and tunnel before closing the rotation record. Do not remove the backup as part of routine installer execution.

The registry remains independent from Gateway server TLS certificates. Agent client certificate rotation and fingerprint overlap/revocation use the separate [`GATEWAY_ADMIN.md`](GATEWAY_ADMIN.md) procedure.
