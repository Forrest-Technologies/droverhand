# Android React release review

**Decision requested.** Maintainers need a recorded review of every component that would ship in an Android release of the shared React host before any distribution. This document grants no approval, no allowlist change, and no exception.

Scope: `client/android` `:app` `releaseRuntimeClasspath` and the unsigned release APK that the current project can package. Debug and release resolve the same 91 external modules. Release uses the `-release` AARs of `react-android` 0.88.2 and `hermes-android` 260318099.0.5. The existing license task inspects only the debug classpaths.

Evidence date: 2026-12-18. JDK 21. Hashes are in this directory.

## Release blockers

These block a distributable Android release of this host. None of them is waived here.

1. **Bolts 1.4.0 PATENTS v2.** `com.parse.bolts:bolts-tasks:1.4.0` is on the release classpath through Fresco 3.7.0 (`imagepipeline`, `imagepipeline-base`, `nativeimagefilters`, `nativeimagetranscoder`). The Maven POM says `BSD License`. The 1.4.0 tag also carries Facebook's `PATENTS` file, titled Additional Grant of Patent Rights Version 2. That grant is not BSD-3-Clause and is not on `licenses/allowed.json`. The published JAR contains classes only: no LICENSE and no PATENTS. Fresco `imagepipeline` classes reference `bolts.Task`, and those classes are present in the unsigned release APK (`classes.dex`). Excluding Bolts without a replacement would break Fresco disk-cache paths.

2. **Hermes native components outside the allowlist.** The stock `hermes-android` 260318099.0.5 release AAR ships `libhermesvm.so`. The unstripped prefab copy of that library contains Boost 1.86.0 Context (`hoost_*` symbols; debug paths under `external/boost/boost_1_86_0`), Dragonbox, Lucent dtoa (`g_dtoa`, `dtoa.c`, `g_fmt.c`), LLVH Support (`external/llvh`, Apache-2.0 with LLVM Exceptions), and ZIP/miniz source paths (`external/zip/src/zip.c`). The stripped JNI library still exports `hoost_make_fcontext`, `hoost_jump_fcontext`, and `hoost_ontop_fcontext`. Boost Software License 1.0, Apache-2.0 WITH LLVM-exception, the Lucent dtoa terms, and the ZIP/Unlicense terms are not on the allowlist. This Android binary is the stock Maven artifact. It is not the iOS pilot rebuild that disabled Boost.Context.

3. **ReactAndroid native components outside a POM-only check.** `libreactnative.so` embeds Folly, glog, double-conversion, Yoga, fmt headers, and Boost 1.83.0 headers. Folly is Apache-2.0, glog and double-conversion are BSD-style, Yoga is MIT. Boost headers remain BSL-1.0. fmt is typically MIT. The `react-android` and `hermes-android` AARs contain no LICENSE or NOTICE files.

4. **OkHttp Public Suffix List under MPL-2.0.** `okhttp-4.9.2.jar` ships `okhttp3/internal/publicsuffix/publicsuffixes.gz` and a NOTICE that places the list under the Mozilla Public License 2.0. The unsigned release APK contains both files. MPL-2.0 is excluded by the repository license policy. The OkHttp POM reports Apache-2.0 only, so a POM check does not see this.

5. **Fresco JPEG transcoder.** `libnative-imagetranscoder.so` embeds libjpeg-turbo 2.1.5.1. That library carries IJG and BSD-style terms. IJG is not on the allowlist. The Fresco POM reports MIT only.

6. **`assembleRelease` fails.** `./gradlew :app:assembleRelease` stops at `generateReleaseLintVitalReportModel` because that task uses `app/build/generated/drover-js-assets` without depending on `bundleAndroidFixtureJs`. An unsigned APK can be packaged by skipping the lint-vital tasks. That is an audit workaround, not a release fix. This review does not edit `build.gradle.kts`.

7. **The release identity is still the development host.** The packaged APK uses application id `com.forresttechnologies.drover.client.dev`, version name `0.1.0-react-dev`, and label `DroverHand (React Dev)`. There is no release signing config. The APK produced here is `app-release-unsigned.apk`.

8. **Notices are not in the APK.** The unsigned APK contains one AndroidX LICENSE file, the OkHttp public-suffix NOTICE, and no React Native, Hermes, Fresco, Bolts, Boost, LLVH, dtoa, or libjpeg-turbo notices.

9. **POM licenses are not the shipped terms.** Every resolved release module has a POM license that normalizes to Apache-2.0, MIT, or BSD. That is not enough. Bolts PATENTS, OkHttp MPL data, and the native libraries above are invisible to `verifyAndroidDependencyLicenses`.

## What the release classpath actually contains

Resolved modules: 92, including `project :app`. Unique resolved artifacts: 85. Gradle listed `androidx.core:core:1.16.0` and `androidx.lifecycle:lifecycle-viewmodel:2.6.2` twice, with the same file hash each time. Full lists and hashes:

- [release-runtime-classpath.txt](release-runtime-classpath.txt)
- [release-pom-licenses.tsv](release-pom-licenses.tsv)
- [expected-release-artifacts.sha256](expected-release-artifacts.sha256)

Direct runtime dependencies remain the pins in `gradle/libs.versions.toml`: React Native 0.88.2, Hermes 260318099.0.5, AndroidX Activity 1.10.1, AppCompat 1.7.0, Core 1.16.0, Window 1.5.1, OkHttp 4.9.2.

Release AAR hashes:

| Artifact | SHA-256 |
| --- | --- |
| `react-android-0.88.2-release.aar` | `4713ca60c27a9c80dc0c6205074983c33fc167a28636733b88aca1fa6b47a08e` |
| `hermes-android-260318099.0.5-release.aar` | `1c171d2ace4057127a91ee543c3fd17206fce5053c2ea85aa9376473f1e200eb` |
| `bolts-tasks-1.4.0.jar` | `9bc51e3eca853a9df2fbac62c2317db2c9ea619b95b5531c30440243daaccee2` |
| `okhttp-4.9.2.jar` | `3b2ee1b768c1df28c30d2fe6b38dda4d2c519210e30ca3d27950618c563c92de` |

The unsigned APK built for this audit, after skipping lint vital, had SHA-256 `60dced75726b19b1790125f11893249d3ac8b667978c019df3f2e74d6367988e` and embedded JS bundle SHA-256 `78cdfc91d4d078d267dfdb710eb90142e2cccfd78c05aa03c8f527382fb1b574`. The arm64 JNI libraries in that APK match the release AAR JNI libraries byte for byte ([native-arm64.sha256](native-arm64.sha256)). Gradle reported that it could not strip those libraries again and packaged them as they were.

Shipped native libraries, all four ABIs (`arm64-v8a`, `armeabi-v7a`, `x86`, `x86_64`):

- From `react-android`: `libc++_shared.so`, `libfbjni.so`, `libhermestooling.so`, `libjsi.so`, `libreactnative.so`
- From `hermes-android`: `libhermesvm.so`
- From Fresco: `libimagepipeline.so`, `libnative-filters.so`, `libnative-imagetranscoder.so`

`libhermesvm.so` needs `libjsi.so`, `libfbjni.so`, and `libc++_shared.so`. `libc++_shared.so` is the Android NDK LLVM libc++.

JavaScript that Metro marked reachable for the Android bundle: 17 packages, checked against `licenses/allowed.json` by `client/bundle.cjs`. That check does not cover native code.

## Bolts and Fresco

`com.facebook.react:react-android:0.88.2` depends on Fresco 3.7.0. Four Fresco POMs declare `com.parse.bolts:bolts-tasks:1.4.0` at runtime. Maven Central currently publishes `bolts-tasks` only through 1.4.0.

The 1.4.0 GitHub tag contains:

- `LICENSE`: Facebook BSD (three-clause), Copyright (c) 2013-present, Facebook, Inc.
- `PATENTS`: Additional Grant of Patent Rights Version 2

The patent grant is perpetual and royalty-free for Necessary Claims in Bolts standing alone. It ends automatically if the recipient starts a Patent Assertion against Facebook or its affiliates, against a party over Facebook software, or against a party relating to the Software. No license is granted for modifications or for combinations with other software. That termination-on-suit term is an extra condition beside the BSD copyright license.

Bolts 1.5.0 exists on GitHub, was re-released under the MIT license, and has no `PATENTS` file. It is not published to Maven Central. Current Fresco 3.7.0 still asks for 1.4.0.

The shared client uses React Native `Image` in conversation, crew, and file-preview screens. Fresco is the Android image pipeline for that component. Dropping Fresco is a product change, not a packaging flag.

## Hermes and React native evidence

Inspection used the release AARs. Prefab copies keep debug info; JNI copies are stripped. Path strings below come from the unstripped arm64 prefab libraries. Symbol names that survive stripping are noted.

| Component | Where the evidence is | Allowlist status | Recommended disposition |
| --- | --- | --- | --- |
| Boost 1.86.0 Context, renamed `hoost` | Unstripped `libhermesvm.so` debug paths; stripped library still exports `hoost_make_fcontext`, `hoost_jump_fcontext`, `hoost_ontop_fcontext` | BSL-1.0 is not allowed | Review BSL-1.0 for this exact Hermes binary, or rebuild Hermes with Boost.Context disabled as the iOS pilot did, then re-audit. Do not treat the iOS result as covering Android. |
| LLVH / LLVM Support | Unstripped `libhermesvm.so` paths `external/llvh/include/llvh/ADT/SmallVector.h` and `external/llvh/lib/Support/SmallVector.cpp`; runtime string `LLVM ERROR` | Apache-2.0 WITH LLVM-exception is not the same SPDX id as Apache-2.0 | Review the LLVM exception and the LLVH LICENSE at tag `hermes-v260318099.0.5`. Preserve notices. |
| Dragonbox | Unstripped `libhermesvm.so` symbols and `external/dragonbox/dragonbox/dragonbox.h`; `FastDoubleToDecimal.cpp` | Dual Apache-2.0 WITH LLVM-exception or BSL-1.0 | Choose one option in the review record and preserve the matching notice. |
| Lucent dtoa | Unstripped paths `external/dtoa/dtoa.c` and `g_fmt.c`; symbols `g_dtoa`, `g_freedtoa` | Lucent terms are not on the allowlist | Review `dtoa.c` and `g_fmt.c` against the Hermes tag. Preserve both notices. |
| ZIP / miniz | Unstripped debug paths `external/zip/src/zip.c` and `miniz.h`. No `zip_*` symbols remained in `nm` output | Unlicense / miniz terms need a file-by-file reading | Inspect a release link map. If ZIP objects remain in the shipped `.so`, remove unused ZIP support or review those files. Debug paths alone do not prove the stripped library still contains the code. |
| Boost 1.83.0 headers | Unstripped `libreactnative.so` paths under `third-party-ndk/boost/boost_1_83_0` | BSL-1.0 | Same Boost review as Hermes, for the ReactAndroid binary. Header use can still compile code into the `.so`. |
| Folly, glog, double-conversion, Yoga | Symbols in `libreactnative.so` and `libjsi.so` | Apache-2.0 / BSD / MIT as declared upstream | Record versions from the React Native 0.88.2 Android build and keep notices. These POM-invisible libraries still need notices in a distribution. |
| fmt | Unstripped `libreactnative.so` path `fmt/include/fmt/base.h` | MIT upstream | Confirm the vendored fmt license file in the React Native 0.88.2 Android third-party tree and keep the notice. |
| libjpeg-turbo 2.1.5.1 | Strings in `libnative-imagetranscoder.so` | IJG + BSD-style | Review IJG terms and keep the copyright line. |
| Android NDK libc++ | `libc++_shared.so` | Apache-2.0 WITH LLVM-exception | Same LLVM-exception review as LLVH. |

`libnative-filters.so` and `libimagepipeline.so` did not show libpng, giflib, or libwebp strings in this inspection. Absence of those strings is not a full codec inventory.

## Safe alternatives

These are options for maintainers. None of them is implemented here.

1. **Keep the current artifacts and review each extra term.** That is the path in #1836: component-specific review, recorded selection, notices, no silent allowlist edit. Until that review is accepted, do not distribute.

2. **Bolts.** Ask Fresco / React Native to move to a published Bolts build whose tag is MIT-only, or vendor a reviewed MIT Bolts artifact under a DroverHand-owned coordinate after a separate supply-chain review. Do not exclude `bolts-tasks` from Fresco without proving image load, disk cache, and transcode still work. Do not substitute Bolts 1.5.0 from GitHub without publishing and pinning it.

3. **Boost.Context in Hermes.** Rebuild `hermes-android` with Boost.Context disabled, matching the iOS pilot, and re-run this audit on the new AAR. Or keep stock Hermes and review BSL-1.0. A private rebuild needs its own hashes, notices, and conformance.

4. **LLVM exception, Dragonbox, dtoa, ZIP, IJG, MPL.** Review each term on its own. MPL-2.0 on the Public Suffix List is file-level copyleft; a review would still need the NOTICE and the unmodified data file. Replacing OkHttp's public-suffix data is possible in principle and is a runtime change this audit does not make.

5. **Stay on the debug host.** The current application id, unsigned release output, and failed `assembleRelease` already keep this tree off a store path. That is the safe default until the reviews above are done.

## What this audit did not do

- No change to `licenses/allowed.json`, `licenses/allowed-exceptions.json`, Gradle files, or the Android README.
- No signing, device install, Play upload, or other distribution.
- No rebuild of Hermes or React Native.
- No link-map proof that ZIP objects survive into stripped `libhermesvm.so`.
- No legal opinion. SPDX-style names above are inventory labels for maintainers.

## How to verify a later candidate

Run [check-release-audit.sh](check-release-audit.sh). If React Native, Hermes, Fresco, OkHttp, or the Android Gradle Plugin changes, regenerate the inventory, re-hash the AARs and JNI libraries, re-inspect the unstripped Hermes and React libraries, and repeat the Bolts tag check. A notice file is not evidence that the matching code shipped, and a POM license is not evidence that extra terms are absent.
