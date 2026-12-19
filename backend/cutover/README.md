# Offline vault rehearsal

A compose install does not need this directory: `docker compose up` backs up and converts a .NET install by itself ([docs/python-backend/upgrade.md](../../docs/python-backend/upgrade.md)). These tools are for rehearsing the conversion on a copy, and for installs that do not run compose.

This directory belongs to the source-side migration rehearsal. Exclude it from all serving images. Use generated data and a private copy of the corresponding key ring. Never run these commands against a shared deployment. Drain all application writers before starting. Retain the original encrypted backup, ring, certificate and previous vault keys until rollback has been retired.

The PowerShell helper calls ASP.NET Core Data Protection with the original Drover application name and purposes. Use an installed ASP.NET Core shared framework matching the runtime of PowerShell. The tested combination used PowerShell 7.6 and ASP.NET Core 10. A separate .NET 11 process successfully opened the restored synthetic vault value. Do not load .NET 11 assemblies directly into a .NET 10 PowerShell process.

From the backend directory, use a private service environment with Database__Host, Database__Database, Database__PasswordFile and DROVER_VAULT_KEYS_FILE. The PostgreSQL account must be able to see every row with row security disabled. The application role cannot do this. Use a separate local clone named drover_rehearsal_ followed by a unique suffix. Set FRAMEWORK to the shared framework version directory and RING to an owner-only key directory. Supply --certificate and optionally --private-key for a certificate-protected ring; they default to the reference server's DataProtection__CertificatePath and DataProtection__CertificateKeyPath. With those settings the new DROVER_VAULT_KEYS_FILE must be protected by the same certificate too: write it with `python -m drover.vault_protection < plain-keys > protected-keys` and delete the plain copy. The hosted preset refuses to start without this. Automatic key generation is disabled outside tests.

```sh
uv run --locked python -m cutover.vault --framework "$FRAMEWORK" --ring "$RING" --clone-name "$Database__Database"
```

The default pass takes an exclusive table lock, rewraps each row, verifies its contents and count, then rolls back. The source helper exchanges bounded binary values through anonymous pipes. No plaintext staging files are required. Any failure before commit aborts the whole transaction. A lost connection around commit requires inspecting the encrypted clone before retrying.

The pass first counts existing rows the new server must not carry over, and fails with their count if it finds any: today, tool grants a bot issued that are marked direct (`tool_grants.is_direct` with `granted_by_bot_id` set), which would keep a tool for a bot whatever an admin later narrows above it. Nothing is changed for you. Correct them on the source, take a new clone and repeat. (The in-place upgrade in `docs/python-backend/upgrade.md` removes them itself, after its verified backup.) The same check runs alone with `uv run --locked python -m cutover.checks --clone-name "$Database__Database"`. A reverse pass skips it.

For an isolated rehearsal only, repeat with --apply-to-clone. Check application reads with synthetic users. Repeat with --reverse to verify rollback and add --apply-to-clone to commit the reverse conversion. Restore the encrypted snapshot if verification fails. These operations deliberately reject mixed input formats.

For an existing Web Push identity, convert the copied web-push-keys file to a new, encrypted file. The tool verifies that the derived public key matches, refuses to replace an existing target, and leaves the original intact.

```sh
uv run --locked python -m cutover.push --framework "$FRAMEWORK" --ring "$RING" --output "$DROVER_PUSH_KEY_FILE"
```

The Web Push identity uses the new vault key file. Verify the public key against the old service before enabling notifications. Rollback uses the original Web Push file. Browser cookies, bearer tokens, connector sign-ins, antiforgery proofs, memory undo tokens and active sandbox proxy credentials are separate continuity checks. This rehearsal does not authorize invalidating them or cutting over a live database.
