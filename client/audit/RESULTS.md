# PR 1858 npm license-blocker results

Evidence date: 2026-12-19. Command: `client/audit/run.sh`. This record grants no license approval, no policy change, and no dependency change.

## What blocked the check

The required job [New dependencies (vulnerabilities and licenses)](https://github.com/Forrest-Technologies/droverhand/actions/runs/50511944235/job/155858038518) failed on head `dd5147e106b86d44c21569f6a8e3a38be49f63bf` with:

```
client/browser/scratch/package-lock.json » css-in-js-utils@3.1.0 – License: CC-BY-4.0 AND MIT
client/browser/scratch/package-lock.json » inline-style-prefixer@7.0.1 – License: CC-BY-4.0 AND MIT
client/package-lock.json » caniuse-lite@1.0.30001835 – License: CC-BY-4.0
client/package-lock.json » jsc-safe-url@0.2.4 – License: 0BSD
client/package-lock.json » unicode-match-property-value-ecmascript@2.2.1 – License: LicenseRef-scancode-unicode AND MIT
```

The workflow allow-list is `Apache-2.0, MIT, BSD-2-Clause, BSD-3-Clause, ISC, PostgreSQL, MS-PL`. [`licenses/allowed.json`](../../licenses/allowed.json) is the same seven identifiers. The PR body named the three `client/package-lock.json` packages. The same check also failed on two scratch packages whose lockfile license is MIT.

GitHub's license strings come from the dependency graph, which uses ClearlyDefined. npm metadata is not the whole input.

## Exact locked inputs

| Package | Version | Lockfile | npm license | GitHub license | Direct requirer |
| --- | --- | --- | --- | --- | --- |
| `caniuse-lite` | 1.0.30001835 | `client/package-lock.json` | CC-BY-4.0 | CC-BY-4.0 | `browserslist@4.29.6` |
| `jsc-safe-url` | 0.2.4 | `client/package-lock.json` | 0BSD | 0BSD | `metro@0.87.4` |
| `unicode-match-property-value-ecmascript` | 2.2.1 | `client/package-lock.json` | MIT | LicenseRef-scancode-unicode AND MIT | `regexpu-core@6.6.0` |
| `css-in-js-utils` | 3.1.0 | `client/browser/scratch/package-lock.json` | MIT | CC-BY-4.0 AND MIT | `inline-style-prefixer@7.0.1` |
| `inline-style-prefixer` | 7.0.1 | `client/browser/scratch/package-lock.json` | MIT | CC-BY-4.0 AND MIT | `react-native-web@0.21.2` |

`caniuse-lite` and `jsc-safe-url` are not marked `dev` in the lockfile. `browserslist` is required by `@babel/helper-compilation-targets@7.29.17` and by `core-js-compat@3.51.0`. `metro@0.87.4` is both a root devDependency and a dependency of other Metro packages. `unicode-match-property-value-ecmascript` is `devOptional` through Babel's regexp helper. The scratch packages sit under the opt-in browser build, which still writes a lockfile that dependency review reads.

Tarball integrity values in the lockfiles matched the npm artifacts inspected for this record. SHA-256 pins are in [pins.json](pins.json).

## Package contents and generated data

### caniuse-lite 1.0.30001835

The published tarball contains 842 files: `LICENSE`, `README.md`, `package.json`, packed browser-support tables under `data/`, and an unpacker under `dist/`. `data/features/` holds 584 generated feature files. `data/agents.js` is a packed dataset, not handwritten application code. `package.json` declares `CC-BY-4.0`. The license file is the Creative Commons Attribution 4.0 International Public License. See [evidence/caniuse-lite-1.0.30001835-LICENSE.txt](evidence/caniuse-lite-1.0.30001835-LICENSE.txt).

Browserslist reads this dataset at Babel transform time to choose compilation targets. That use can change transformed output without copying the dataset into the application bundle. Source maps list runtime modules, so they cannot show that transform-time read.

### jsc-safe-url 0.2.4

The published tarball contains five files: `LICENSE`, `README.md`, `package.json`, `index.js`, and `index.d.ts`. There is no separate generated dataset. `LICENSE` is Zero-Clause BSD. Metro 0.87.4 requires the package from `src/DeltaBundler/Serializers/helpers/js.js`, `hmrJSBundle.js`, `Server.js`, and `parseBundleOptionsFromBundleRequestUrl.js` to rewrite JavaScriptCore stack-trace URLs. Those call sites are bundler and server code. They are not React Native application modules.

### unicode-match-property-value-ecmascript 2.2.1

The published tarball contains five files: `LICENSE-MIT.txt`, `README.md`, `package.json`, `index.js`, and generated `data/mappings.js`. `package.json` and the README declare MIT. `LICENSE-MIT.txt` is the MIT grant to Mathias Bynens. `data/mappings.js` is a generated map of Unicode property-value aliases, including `Caucasian_Albanian`. The published files contain no Unicode license text.

ClearlyDefined harvest `1.7.0` for this version declares `LicenseRef-scancode-unicode AND MIT` and attributes that expression to `README.md`. GitHub reported the same expression. `regexpu-core@6.6.0` requires the package from `rewrite-pattern.js` while Babel rewrites Unicode regexp patterns. The rewritten application code can change. The matcher package itself is a transform-time input.

Related lockfile packages that this failing check did **not** list:

| Package | Version | npm license | Why it still matters |
| --- | --- | --- | --- |
| `unicode-match-property-ecmascript` | 2.0.0 | MIT | Same Babel regexp path. ClearlyDefined currently declares MIT |
| `unicode-canonical-property-names-ecmascript` | 2.0.1 | MIT | Generated property-name set. ClearlyDefined currently discovers Unicode AND MIT on the README while declaring MIT |
| `unicode-property-aliases-ecmascript` | 2.2.0 | MIT | Generated alias map from Unicode `PropertyAliases.txt`. ClearlyDefined currently declares LicenseRef-scancode-unicode AND MIT |
| `regenerate-unicode-properties` | 10.3.0 | MIT | 459 files of generated Unicode 18.0.0 property tables |

A later dependency-graph refresh could add one of those packages to the failing check. This audit does not treat their current absence from the CI list as a license finding.

[`docs/architecture/05-dependencies.md`](../../docs/architecture/05-dependencies.md) lists Unicode among allowed licenses. [`AGENTS.md`](../../AGENTS.md), [`licenses/allowed.json`](../../licenses/allowed.json), and [`.github/workflows/security.yml`](../../.github/workflows/security.yml) do not. ICU Unicode data already ships in the native client under a separate recorded notice. That existing Unicode admission does not cover this npm package, and this audit does not extend it.

### css-in-js-utils 3.1.0 and inline-style-prefixer 7.0.1

Both packages declare MIT in `package.json` and ship an MIT `LICENSE`. Each README says the documentation is licensed under Creative Commons Attribution 4.0. ClearlyDefined records `CC-BY-4.0 AND MIT` from that README sentence. GitHub reported the same expression.

`inline-style-prefixer` ships generated prefix maps in `lib/data.js` and `es/data.js`. Its generator sources call `caniuse-api`, but `caniuse-api` is a package `devDependency` and is not in the scratch lockfile. The published runtime files contain caniuse.com comments, not the caniuse-lite dataset.

These two packages are runtime dependencies of `react-native-web@0.21.2`. Unlike the three transform-time packages, they can enter the browser bundle. The scratch license check in `client/browser/build.mjs` reads npm `package.json` licenses against `licenses/allowed.json`, so it currently accepts MIT and does not see GitHub's CC-BY-4.0 AND MIT classification.

## Output inclusion

This checkout has no `client/dist` tree. This audit did not rebuild native or web bundles.

The PR 1858 body recorded an earlier local observation at `37a8cfe`: Metro native source maps listed 17 runtime packages each for iOS and Android, a browser build with source maps listed 447 sections, and none of `caniuse-lite`, `jsc-safe-url`, or `unicode-match-property-value-ecmascript` appeared as runtime modules. That observation is consistent with the transform-time and bundler-time roles above. It is not a current rebuild, and it does not cover `css-in-js-utils` or `inline-style-prefixer`.

Source maps cannot rule out transformed or embedded data. The checker therefore also searches generated outputs for packed caniuse feature titles, the Unicode alias `Caucasian_Albanian`, and the jsc-safe-url source comment. A later bundle or map that contains those markers fails the audit.

## What this inspection did not do

- No `npm ci`, Metro rebuild, browser build, device run, or Docker
- No edit to lockfiles, `licenses/allowed.json`, `licenses/allowed-exceptions.json`, or workflows
- No license exception, allow-list addition, or `allow-dependencies-licenses` entry
- No claim that missing source-map modules clear the dependency-review check
