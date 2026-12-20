# Android release license decisions

For #1836, review the Android package `ai.droverhand.client` separately from the [iOS pilot](ios-pilot-license-review.md). The [decision sheet](mobile-preview-license-decisions.md) records a 2026-12-19 reported targeted acceptance of the OkHttp Public Suffix List and a reported provisional acceptance of Bolts 1.4.0. Those reports grant no approval, no policy amendment and no permission to distribute. The local unsigned 0.1.0 (1) APK and Play bundle passed packaging checks. Distribution preflight still reported 12 pending items. The experiments and release tooling are on the client integration branch, outside this policy PR.

## Decision 1. Keep cookie behavior or wait for a replacement

**Current rule.** MPL in a shipped artifact [needs approval](05-dependencies.md#licenses-that-need-approval). The [development-only rule](05-dependencies.md#development-only-tools) cannot cover data in an APK or Play bundle. Without approval this build stays blocked until an independently licensed equivalent passes compatibility tests or upstream removes the dependency safely.

**Recommendation for a separate vote.** Consider the following approval only for the pinned Android resource. Accepting this review document approves nothing. The 2026-12-19 report records targeted acceptance of this exact dataset. That report is not in force. Record the approval in the policy's [approvals table](05-dependencies.md#licenses-that-need-approval) and require the evidence below before release.

> Android may distribute the unmodified Public Suffix List resource bundled in OkHttp 4.9.2 under MPL-2.0 after independent approval of its exact source, packaged hashes, attribution and recipient access to source. This exception covers only the identified data file. It grants no permission for MPL code, other data, other versions or other targets.

The [upstream notice](https://github.com/square/okhttp/blob/parent-4.9.2/okhttp/src/main/resources/okhttp3/internal/publicsuffix/NOTICE) identifies the compiled list. React Native still uses OkHttp for cookies even though the dedicated streaming client disables cookies. In the JVM experiment, removing the list caused an exception followed by blocked lookups. Returning null rejected 14 accepted parent-domain cases. Each simplified rule accepted six rejected cases, including public suffixes such as `co.uk` and `github.io`. Android system cookie storage was outside that test.

Before any exception takes effect, require the following evidence under [MPL §§3.1–3.4](https://www.mozilla.org/en-US/MPL/2.0/#responsibilities).

1. Identify and archive the exact corresponding editable list and its notices. Document how to reproduce the compiled data. A link to today's list cannot establish a match.
2. Make the matching source available under MPL-2.0 and include durable retrieval instructions and license information with the release. Verify access from the tester's perspective.
3. Check both packages against the following SHA-256 values and record the data separately in the release inventory. Repeat review on any input change.

| OkHttp 4.9.2 input | SHA-256 |
| --- | --- |
| JAR | `3b2ee1b768c1df28c30d2fe6b38dda4d2c519210e30ca3d27950618c563c92de` |
| `publicsuffixes.gz` | `a1ef3d0e4ec2cbce14c1884ab0f3a4fef46e258de83530dc562ebb805bdb12fd` |
| `NOTICE` | `8a9c58fbded5ea3474315e4a9824ca8b1486098a1a03e897e0b19419d5e1876a` |

### Public Suffix List source

[OkHttp's editable list at the 4.9.2 release commit](https://raw.githubusercontent.com/square/okhttp/3edf17ca8a5048912d19e84d0fc2a7941a97c07d/okhttp/src/test/resources/okhttp3/internal/publicsuffix/public_suffix_list.dat) is publicly downloadable and has SHA-256 `cbbaa4b3ff5a9683c86c43ac1739dd9dc937fd0464f5e301aeb4728600581e4e`. The APK and bundle notices carry this link and the MPL license text.

To reproduce the data, apply the [upstream generator's transformation](https://github.com/square/okhttp/blob/3edf17ca8a5048912d19e84d0fc2a7941a97c07d/okhttp/src/test/java/okhttp3/internal/publicsuffix/PublicSuffixListGenerator.java) to the pinned file. Skip comments and blank lines, separate lines beginning with `!` and remove that prefix, then sort each set by UTF-8 bytes. Join each set with a newline after every rule. Write the normal rules and then the exceptions, each prefixed by its byte length as a four-byte big-endian integer. The 8,845 rules and eight exceptions reproduce the decompressed resource byte for byte, with SHA-256 `431223ad7c331d1bbfc0e8d5096aa49831408383ccc064b6c8e35e2d4322acf5`.

## Decision 2. Replace Bolts 1.4.0

The tagged source adds patent terms. [Decision D](mobile-preview-license-decisions.md#record-the-votes) proposes a temporary exception for internal Play testing while replacement proceeds. The 2026-12-19 report records provisional acceptance of that component. Keep 1.4.0 blocked unless every condition is met. Review a reproducible build of only `bolts-tasks` from [MIT 1.5.0](https://github.com/BoltsFramework/Bolts-Android/tree/54e9cb8bdd4950aa4d418dcbc0ea65414762aef5). The repository is archived and the tag is unsigned. No published replacement was verified. A temporary debug APK passed image loading, offline cache after restart and JPEG transcode on a foldable emulator.

Before adopting, assign maintenance ownership, review the pinned source and build recipe, verify the resulting JAR hash, include the MIT notice and prove that 1.4.0 is absent from both release artifacts. Repeat the image tests on a release candidate. If the source build is declined, pursue a reviewed upstream replacement. The preview exception expires independently.

## Decision 3. Ship the notices of the permissive native inputs

Every input below is under a [permissive license](05-dependencies.md#permissive-licenses) and needs no approval. What each still needs is its notice in the package. The table covers the other ten pending items.

| Input | License and what is left |
| --- | --- |
| fast_float 8.0.0 and 8.1.0 | MIT, taken from the choice upstream offers. |
| React Native 0.88.2 Boost 1.83 headers | BSL-1.0. Allowed. |
| Hermes 260318099.0.5 Boost.Context 1.86 | BSL-1.0. Allowed in all four ABIs. No rebuild without Context is needed. |
| Hermes LLVH | Apache-2.0 WITH LLVM-exception, NCSA and the Unicode license are allowed. Match the embedded regex and Solar Designer texts to an allowlist identifier, or add one. |
| Hermes Dragonbox | Apache-2.0 WITH LLVM-exception, taken from the choice upstream offers. |
| Hermes dtoa and g_fmt | dtoa (Lucent). Allowed. Keep both notices in the packages and supporting documentation. |
| Hermes ZIP/miniz | Debug paths remained but no live code or data was found. Whether it is linked in decides only whether a notice ships. Use a link map if inconclusive. |
| NDK 27.1.12297006 libc++ | Apache-2.0 WITH LLVM-exception. Allowed. Ship the toolchain notice for the shared and static runtime copies. |
| Fresco 3.7.0 libjpeg-turbo 2.1.5.1 | IJG and BSD-3-Clause. Allowed. Verify the acknowledgment in accompanying documentation. |
| libjpeg-turbo Arm SIMD | Zlib. Allowed. Check the Arm inventory and notices. |

A missing notice keeps distribution blocked, including internal testing through Play.
