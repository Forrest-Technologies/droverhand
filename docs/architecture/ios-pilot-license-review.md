# DroverHand 0.1.0 (2) • iOS license review

**Decision requested.** Should maintainers allow [component-specific review](05-dependencies.md#bundled-component-review) for permissive terms outside the package allowlist? We recommend this approach to keep upstream updates practical for a small team. Keeping the current blanket exclusion would require removing, replacing or rebuilding affected dependencies.

This private evaluation of React Native 0.88.2 grants no policy exceptions or legal clearance. Each input below remains pending. The scope is the iOS device build only.

IPA SHA-256 `02e5937bebc66ccfbeaef26b71654689a935971add626a97ecb72e3efa69ca31`

## Later iOS preview candidate

The newer bridge-free candidate contains SocketRocket 0.7.1 with a separate Facebook patent grant. See [decision C and the binary evidence](mobile-preview-license-decisions.md#record-the-votes). The 2026-12-19 report records provisional acceptance of that component. That report is not counsel clearance and does not authorize distribution. The historical pilot hashes below do not identify the new candidate.

## Evidence from this build

The signed package’s main.jsbundle matches the audited Metro output by SHA-256 (`9cd912ebbfd2e270c234fba09a32d65331c5c50eca04ecf9e0dfbcf178f8b88c`). The 17 JavaScript runtime packages declare MIT. The five reviewed managed dependencies declare MIT or BSD-2-Clause. These counts exclude native code in the runtimes. Payload/Live.app/Notices.txt matches the lab notice file byte for byte. A notice alone does not prove that code shipped or that all obligations are met.

## Decisions before broader distribution

| Input | Evidence | Recommended disposition |
| --- | --- | --- |
| Boost | Hermes 260318099.0.5 was rebuilt with Boost.Context disabled. Its former context symbols are absent. ReactNativeDependencies separately carries Boost 1.84 resource metadata and a privacy manifest. | Preserve the manifest. Inspect preprocessed source or compiler dependency files for header use. If present, review BSL-1.0. If approved, evaluate using stock Hermes again to avoid maintaining a fork, including a separate review of the stock Boost.Context version. |
| LLVM support and Dragonbox | Hermes uses LLVM support. FastDoubleToDecimal.cpp uses Dragonbox, which offers Apache-2.0 WITH LLVM-exception or BSL-1.0. | Review the full Apache expression for LLVM and choose the same option for Dragonbox. Record the selection and preserve notices. |
| Lucent number conversion | Number.cpp calls g_dtoa. Both dtoa.c and g_fmt.c notices are in the IPA. | Review both notices against the exact source. Preserve them in copies and supporting documentation. |
| ZIP | zip.c.o enters libhermesvm_a.a. CompilerDriver uses zip_open. The archive alone cannot establish inclusion in the app. | Inspect a release link map and dead-stripped objects. If included, remove unused ZIP support or review the Unlicense and embedded sources individually. |
| Platform differences | Catalyst uses a different engine build. The pilot also contains the .NET runtime. | Verify each target independently and regenerate the inventory after removing the bridge. |

## How to verify a candidate release

The private pilot artifacts are outside this repository. The hashes identify the evidence reviewed. Repeat these checks on the actual candidate before approving any input.

1. Hash the IPA and its embedded `main.jsbundle` with SHA-256. Trace Metro production sources to locked npm versions. Compare restored managed runtime assets with files in the app.
2. Match shipped framework UUIDs to build outputs. Inspect the release link map, compiler dependencies and build flags alongside symbols. Stripping can hide symbols and headers can contribute code without exporting any.
3. Compare the packaged notices with the selected upstream terms and required copyright notices. Check supporting documentation too. Record the evidence and any unresolved items for each target.

Removing the managed bridge changes the inventory. Repeat the checks for that build and review the native engine separately.

## References

[Hermes source for this version](https://github.com/facebook/hermes/tree/hermes-v260318099.0.5)

[Boost](https://www.boost.org/LICENSE_1_0.txt) · [LLVM](https://llvm.org/docs/DeveloperPolicy.html) · [dtoa](https://spdx.org/licenses/dtoa.html) · [Unlicense](https://spdx.org/licenses/Unlicense.html)
