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

[pending-reviews.json](pending-reviews.json) lists what needs a decision. [preview-approvals.json](preview-approvals.json) holds the evidence, for iOS and the Mac apart. A review stays open on a platform until its evidence there is complete. Keep the item in the list after approval: its terms are still outside the allowlist, and changed inputs require a new review. Unsigned local staging builds succeed either way.

## Record an approval

`tools/preview_approvals.py` checks the form of the record offline. It cannot open a link, so the reviewer of the change must open each one and confirm who wrote it and which scope it quotes. Nothing in `reports` counts as an approval.

1. Run `python3 client/apple/tools/apple_preview.py scopes`. It prints each scope with its SHA-256.
2. Each maintainer approves that SHA-256 in their own GitHub review or comment.
3. Add both approvals in a reviewed pull request. SocketRocket also needs `counsel` and `replacement`.

```json
{
  "approvals": [
    { "maintainer": "<GitHub login>", "date": "<YYYY-MM-DD>", "link": "<link to their review or comment>", "scope": "<SHA-256>" }
  ],
  "counsel": {
    "date": "<YYYY-MM-DD>", "link": "<link to the recorded disposition>", "scope": "<SHA-256>",
    "exposure": "resolved", "distributingEntities": ["<legal name>"]
  },
  "replacement": { "owner": "<GitHub login>", "reviewBy": "<YYYY-MM-DD>" }
}
```

Do not publish privileged advice. SocketRocket approvals expire six months after the second one. The other reviews remain valid for unchanged inputs. To renew, replace both with new ones.

Run `python3 client/apple/tools/test-notices.py` and `python3 client/audit/test_native_notices.py` for the offline checks. They need no Apple SDK.

The iOS Hermes slice in `sdk/local/hermesvm.xcframework` is the Boost.Context-disabled rebuild. React Native still carries Boost headers, so the Boost license ships in both packages.
