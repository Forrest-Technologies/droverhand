# Client npm license-blocker audit

This directory records the exact npm inputs that made the required check `New dependencies (vulnerabilities and licenses)` fail on [PR 1858](https://github.com/Forrest-Technologies/droverhand/pull/1858). It supports [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836) and [#1838](https://github.com/Forrest-Technologies/droverhand/issues/1838). It grants no license approval, no allowlist change, no lockfile change, and no permission to treat a missing source-map module as clearance.

The GitHub dependency-review check reads lockfiles. It does not use Metro source maps. Absence of a package from a source map does not make that package disappear from the lockfile.

## What to read

| File | Purpose |
| --- | --- |
| [RESULTS.md](RESULTS.md) | Locked inputs, package contents, generated data, and output inclusion |
| [MAINTAINER-REVIEW.md](MAINTAINER-REVIEW.md) | Historical recommendations before #1860 |
| [REMAINING-DECISIONS.md](REMAINING-DECISIONS.md) | Current N1–N5 scope and settled policy |
| [pins.json](pins.json) | Lockfile, tarball, generated-data, and policy hashes |
| [evidence/](evidence/) | Exact license texts and the CI license-failure excerpt |
| [check.py](check.py) | Reproducible checks |
| [test_check.py](test_check.py) | Negative tests for policy edits, lockfile drift, and output inclusion |
| [native_notices.py](native_notices.py) | License inventory checks for the Android and Apple hosts, tested by [test_native_notices.py](test_native_notices.py) |

## How to re-run the checks

From the repository root:

```sh
client/audit/run.sh
```

The default run checks lockfiles, policy files, and vendored license texts. It does not install npm packages and does not rebuild Metro. If `client/node_modules` or `client/browser/scratch/node_modules` is present, it also hashes the installed package files and generated data. If `client/dist` is present, it scans bundles and source maps for the blocked modules and for generated-data markers.

```sh
client/audit/run.sh --require-packages --require-outputs
```

Use those flags only after a clean install and after native or web outputs exist. A passing run confirms the recorded pins. The dependency-review check stays required.
