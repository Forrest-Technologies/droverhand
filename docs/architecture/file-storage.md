# Space file storage

Space owners and admins choose where new attachments, generated files, project files, bot pictures and imported skill archives go. Postgres keeps file metadata, ownership, quotas and access rules. A storage change does not move old objects. Keep previous destinations accessible until their last file is removed.

## Deployment and recovery

- Local storage needs a persistent volume writable by uid 1654. Compose mounts the existing named volume at `/data` in both API and worker. An explicit `Files__Root` wins. Existing deployments that mounted `/var/lib/drover/files` can leave it mounted. Space directories are mode 0700 and files 0600, owned by the server account. The authenticated space and user determine visibility through PostgreSQL row security. No user-supplied filename or directory enters a storage key.
- For S3, provision a private bucket in the selected region. For Azure Blob, provision a private container and a dedicated storage account. For WebDAV, provision a collection, set `DROVER_FILES_WEBDAV_BASE_URLS` to the comma-separated exact HTTPS collection addresses on every API and worker, and restart them. Redirects and private network destinations are refused. Use an app password. WebDAV must support MKCOL. Grant put, read and delete access under the space prefix. Do not expose a public download endpoint.
- Back up the database, vault key ring, local volume and every remote destination together. Preserve all keys that protect existing objects. Losing them can make files unrecoverable. Restore into an isolated deployment and verify downloads from every historical destination. Avoid downgrading to a server without remote storage support once a remote destination has been selected.
- A remote transfer uses private temporary disk for plaintext and ciphertext. Budget for both at the maximum file size times concurrent transfers. Per-file AES-GCM keys are wrapped by Vault with the space and file IDs. Neither a bucket reader nor another space can open those bytes. Downloads authenticate before delivery.
- `file_destinations` holds Vault-sealed connection details. One active record per space selects new writes. Re-saving the same address rotates credentials for its existing files. `file_locations` preserves the original destination through deletion. Absent mappings mean local storage. A remote upload reservation expires after one day unless finalized in the file transaction. A deletion schedules a fallback retry after one hour. The cleanup worker claims at most 50 expired locations for five minutes through `sys.claim_orphan_file_locations()`, which can return only space and file IDs. Provider I/O happens outside database transactions. A provider outage never changes the selection to local.

## Space settings contract

Use `/api/spaces/{space_id}/file-storage`. GET returns the selected public fields. POST to its `/test` child probes a candidate without saving it (204). PUT probes and selects it (200). A remote probe writes, reads, compares and deletes random bytes under a fresh key. Use the discriminated request in [OpenAPI](../../contracts/openapi/v1.json). Submit only these fields.

| kind | Required additional fields |
| --- | --- |
| local | None |
| s3 | bucket, region, accessKey, secret |
| azure | account, container, secret (Base64 account key) |
| webdav | endpoint, username, secret (app password) |

Credentials are write-only and required for each remote submission. Never store them on a device. Invalid configuration returns 400, non-admin access returns 403, and connection failures return 503. An unsuccessful probe leaves the selection unchanged.

Owners and admins use **Settings**, **This space**, **Storage**. The screen keeps credentials in memory only, clears them after a successful test or save, and reads the selection again after a save attempt. A save with no definite answer is shown as unconfirmed until the person checks again. A read can't confirm replaced credentials. A refusal with 403 stops test and save until a read is allowed.

## Sandbox access

The sandbox has no mount of the server volume and receives no provider credentials. Both Docker images expose `/data` as the `data` folder in the sandbox's own mounted home. An authorized `sandbox.run` may specify one canonical `attachment_id`. The server checks that the message is still in the active conversation and its audience covers the sandbox, then stages the file at `$HOME/data/<attachment_id>`. It checks again after reading storage. Private data cannot enter a multi-member sandbox. A shared conversation exposes only sent attachments. The sandbox copy follows the existing home volume lifecycle. Use `sandbox.share_file` to publish edits as a new conversation file. Changes do not automatically overwrite the original.
