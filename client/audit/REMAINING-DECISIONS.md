# Remaining decisions

This audit records evidence for [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836) and the React baseline in [#1838](https://github.com/Forrest-Technologies/droverhand/issues/1838). It grants no license approval, no allowlist change, and no dependency change.

1. **Dependency-review remains blocking.** PR 1858 still introduces five lockfile packages whose GitHub license expressions are outside the workflow allow-list. This audit does not clear that check.
2. **0BSD for `jsc-safe-url@0.2.4`.** Decide whether maintainers will keep blocking 0BSD, or later review a scoped allow-list addition for this Metro helper. Either choice is a policy decision.
3. **CC-BY-4.0 for `caniuse-lite@1.0.30001835`.** Decide whether transform-time use of the Browserslist dataset needs a scoped CC-BY-4.0 review, attribution if any artifact shares the data, or a replacement. No replacement was adopted here.
4. **Unicode classification for `unicode-match-property-value-ecmascript@2.2.1`.** npm says MIT. GitHub says LicenseRef-scancode-unicode AND MIT. The published generated file is Unicode property-value alias data. Decide whether that is a metadata correction or a Unicode-data review. Include the sibling Unicode packages in that decision.
5. **Scratch browser packages.** `css-in-js-utils@3.1.0` and `inline-style-prefixer@7.0.1` failed the same check as CC-BY-4.0 AND MIT because of README documentation sentences. The scratch npm license check does not see that classification. Decide whether those README terms need a scoped review before the browser proof is treated as a distribution input.
6. **Output rebuild.** This checkout had no `client/dist` outputs, and this audit did not rebuild them. A later native or web build should re-run `client/audit/run.sh --require-outputs` against the new bundles and source maps, including generated-data markers.
7. **Installed-package rehash.** Re-run with `--require-packages` after `npm ci` if a reviewer wants the tarball contents hashed from `node_modules` rather than from the vendored license texts and lockfile pins.
8. **Policy and docs mismatch.** `docs/architecture/05-dependencies.md` lists Unicode. `AGENTS.md`, `licenses/allowed.json`, and the dependency-review workflow do not. Aligning those texts is a separate documentation and policy change.

## What this change does not do

- No edit to `licenses/allowed.json` or `licenses/allowed-exceptions.json`
- No workflow, lockfile, or package change
- No license exception
- No approval of CC-BY-4.0, 0BSD, Unicode, or LicenseRef-scancode-unicode
