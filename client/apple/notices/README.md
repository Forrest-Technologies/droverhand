# Apple third-party notices

This directory holds the vendored license texts and the pending-review list used to package notices into the unsigned iOS TestFlight and Mac Catalyst candidates. It grants no license approval, no allowlist change, and no permission to distribute.

The packagers `client/apple/tools/package-notices.py` and `package-catalyst-notices.py` read:

- the hashed texts in `texts/`
- the component inventory in [components.json](components.json)
- the Hermes MIT license from the pinned SDK, read in place
- LICENSE files of JavaScript packages recorded for the Apple host bundle

They write a deterministic `THIRD-PARTY-NOTICES.txt` into the staging app.

## Component inventory

[components.json](components.json) lists each native component with its license terms, its notice texts and the open reviews that hold it. Where upstream offers a choice, it records the selected option. `client/audit/native_notices.py` compares the inventory with the [license policy](../../../docs/architecture/05-dependencies.md#permissive-licenses):

- Terms on `licenses/allowed.json` need no review.
- Any other term needs an open review of kind `approval` or `terms`. Deleting the review makes packaging and preflight fail.
- A license review of permitted terms also fails, so the list cannot go stale.
- A review of kind `obligation` covers something that permitted terms ask for and a package check cannot prove.

## Distribution preflight

Both preflights check the exact unsigned app. It must carry every notice text word for word and the current review list. Its three embedded frameworks must match the hashes in [the audit pins](../audit/pins.json), recorded apart for iOS and Mac Catalyst. Signing rewrites those files, so run preflight before signing.

[pending-reviews.json](pending-reviews.json) inventories terms that need the [Apple preview policy](../../../docs/architecture/05-dependencies.md#apple-previews). Removing a required entry fails the inventory check.

## Record an approval

Review changes in one PR. Run `python3 client/apple/tools/apple_preview.py scopes` from the repository root. Compare the printed inputs with the policy and audit, including the exact iOS and Catalyst binaries. Update the affected digests in [preview-approvals.json](preview-approvals.json) in that PR. An independent maintainer reviews the change before merge. The two digests detect changes automatically. Nobody needs to post them in a comment.

Run `python3 client/apple/tools/test-notices.py` and `python3 client/audit/test_native_notices.py` for the offline checks. Both packages carry the Boost license. The upstream iOS binary includes Boost.Context. Catalyst uses its own slice from the same archive.
