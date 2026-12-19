# Scoped recommendation for the PR 1858 npm license blockers

This packet organizes lockfile, package, generated-data, and CI evidence for maintainers. It grants no license approval, no waiver, no allowlist or policy change, no removal of the dependency-review blocker, and no legal clearance.

Keep the required check fail-closed until a later reviewed change records a decision. Do not add `license-check: false`, `allow-dependencies-licenses`, rewritten lockfile license fields, or a source-map exception.

## Recommended dispositions

These are recommendations only.

| Package | Exact input | Current policy | Recommendation |
| --- | --- | --- | --- |
| `jsc-safe-url` 0.2.4 | Metro 0.87.4 bundler helper. 0BSD. Five published files, no generated dataset | 0BSD is outside `licenses/allowed.json` and the workflow allow-list | Review 0BSD as a possible later allow-list addition for this exact Metro input, or keep the check blocking. 0BSD is a zero-clause permissive grant. Adding it would still be a policy change, which this audit does not make. Replacing Metro's helper would be a separate dependency change |
| `caniuse-lite` 1.0.30001835 | Browserslist dataset used by Babel target selection. CC-BY-4.0. 842 files, including 584 generated feature tables | CC-BY-4.0 is outside the allow-list. CC-BY-4.0 requires attribution when the licensed material is shared | Do not treat build-only use as automatic clearance. If a later review admits this exact version, scope it to the locked tarball, keep the CC-BY-4.0 text, and decide whether any distributed artifact shares the dataset or only uses it at transform time. No maintained allow-list replacement for the Browserslist dataset was identified here |
| `unicode-match-property-value-ecmascript` 2.2.1 | Babel `regexpu-core` transform input. npm MIT. Generated `data/mappings.js`. GitHub reports LicenseRef-scancode-unicode AND MIT | MIT is allowed. Unicode and LicenseRef-scancode-unicode are not on the enforced allow-list | Review the published files, not only npm metadata. The tarball has MIT texts and generated Unicode property-value aliases, and no Unicode license file. Decide whether ScanCode's README classification is a metadata correction or a Unicode-data admission. Keep sibling Unicode packages in the same review, because ClearlyDefined already classifies `unicode-property-aliases-ecmascript@2.2.0` the same way even though this CI run did not fail on it. Do not copy the native ICU Unicode admission onto this npm package without that review |
| `css-in-js-utils` 3.1.0 | Scratch browser graph, required by `inline-style-prefixer`. npm MIT. README places documentation under CC-BY-4.0 | GitHub reports CC-BY-4.0 AND MIT. The scratch npm license check currently sees MIT only | Review the README documentation sentence separately from the MIT code license. If the browser proof ships or hosts `react-native-web`, this package can be a runtime input, so source-map or bundle inspection is required on that output |
| `inline-style-prefixer` 7.0.1 | Direct runtime dependency of `react-native-web@0.21.2`. npm MIT. README places documentation under CC-BY-4.0. Generated prefix maps ship in `lib/data.js` | Same GitHub classification as `css-in-js-utils` | Same scoped review as `css-in-js-utils`. Confirm whether a later browser bundle contains the prefixer runtime. The published generator's `caniuse-api` dependency is not in the scratch lockfile |

## Policy-compliant paths that stay closed here

1. Leave the dependency-review check failing. That is the current repository behavior.
2. A later maintainer change may add a scoped review record, a metadata correction, or an allow-list identifier. That change would edit policy files and needs its own review. This audit does not prepare that edit.
3. A later replacement or removal of a blocked package would edit the lockfile and needs its own review. This audit does not prepare that edit.

## Paths that are not recommended

- Weakening `.github/workflows/security.yml`
- Adding these packages to `licenses/allowed-exceptions.json` without a recorded exact-version review
- Treating npm `MIT` as enough when GitHub reports a compound expression
- Treating missing source-map modules as proof that generated data was not used
- Expanding the native ICU Unicode notice to cover Babel's Unicode helper packages
