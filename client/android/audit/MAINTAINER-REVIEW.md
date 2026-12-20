# Android Native Permissive-License Maintainer Review Packet (#1836)

> **Later policy change.** This record predates the [permissive license rule](../../../docs/architecture/05-dependencies.md#permissive-licenses). Its evidence still holds. Its allowlist statements and its list of blockers do not. See [REMAINING-DECISIONS.md](REMAINING-DECISIONS.md) for what is open now.

**Audience:** Steven (`steven-forresttechnologies`) and Brian (`VelocityLabs`)  
**Tracking issue:** [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836) · Proposed policy process: PR [#1837](https://github.com/Forrest-Technologies/droverhand/pull/1837) (`docs/1836-native-license-review`)  
**Target:** Android release of `ai.droverhand.client` (`client/android`), all 4 ABIs (`arm64-v8a`, `armeabi-v7a`, `x86`, `x86_64`)  
**Evidence date:** 2026-12-18  
**Reproducible read-only verifier:** [`review/verify-permissive-evidence.py`](review/verify-permissive-evidence.py)

> **Non-approval notice.** This review packet organizes primary binary and upstream source evidence, flags missing notice and documentation obligations, and proposes scoped decisions for maintainer sign-off. It grants **no license approval, no waiver, no allowlist or policy change, no removal of preflight blockers, no signing, and no legal clearance**. Distribution preflight in [`../tools/preflight-distribution.py`](../tools/preflight-distribution.py) and [`../notices/pending-reviews.json`](../notices/pending-reviews.json) stays fail-closed.

---

## Packaging update

The original findings below describe the package before remediation. The current [manifest](../notices/manifest.json) replaces the legacy system notice with the libc++ and libc++abi sections of NDK r27b NOTICE.toolchain. It adds the Dragonbox Apache option, the LLVH Unicode, regex and MD5 notices and the ARM JPEG SIMD notice. The SBOM records the LLVH components and Zlib. The [Android documentation](../README.md#native-component-notices) includes the IJG acknowledgment and Lucent notices.

All eleven original review items remain open. The addition of ARM SIMD brings the total to **12**. No component has been approved. The [decision worksheet](#maintainer-decision-worksheet-for-follow-up-decision-pr) reflects the current package.

## Original audit scope

This packet covers **8 of the 11** original items in [`client/android/notices/pending-reviews.json`](../notices/pending-reviews.json), grouped into the 6 remaining native permissive-license review topics, plus **3 newly uncovered gaps** inside those same binaries:

- **In scope (this packet):**
  1. `fast_float` MIT option and exact versions (`fast-float-boost-option`)
  2. LLVM Exception & NDK C++ runtime (`hermes-llvh`, `ndk-libcxx-llvm-exception`, plus newly found LLVH legacy `NCSA` / `ConvertUTF` / `BSD-3-Clause` regex / `MD5` sub-components and wrong NDK notice file)
  3. Dragonbox (`hermes-dragonbox`)
  4. Boost headers & Boost.Context (`reactnative-boost-headers`, `hermes-boost-context`)
  5. Lucent `dtoa` (`hermes-lucent-dtoa`)
  6. IJG / `libjpeg-turbo` (`fresco-libjpeg-turbo-ijg`, plus newly found `Zlib`-licensed ARM NEON SIMD)
- **Out of scope (handled by sibling reviews):**
  - `bolts-patents-v2` (`com.parse.bolts:bolts-tasks:1.4.0`)
  - `okhttp-public-suffix-mpl` (`com.squareup.okhttp3:okhttp:4.9.2` `publicsuffixes.gz`)
  - `hermes-zip-unproven` (`hermes-android` 260318099.0.5 `external/zip` / `miniz`)

---

## Executive Decision Queue (Prioritized by Impact)

Ordered by release clearance leverage, fork-avoidance impact, and active compliance defects discovered in current notice packaging.

| Priority | Topic & Pending ID(s) | Exact Shipped Version(s) | Policy Path Needed | Active Defects / Missing Obligations | Recommended Scoped Decision |
| --- | --- | --- | --- | --- | --- |
| **P1** | **`fast_float`** (`fast-float-boost-option`) | **8.0.0** in `libreactnative.so`; **8.1.0** in `libhermesvm.so` | **Current allowlist (`MIT`)** — no policy change required | None in license text (`fastfloat-LICENSE-MIT.txt` matches both tags byte-for-byte). Only needs recorded option selection and SBOM/notice cleanup to drop unchosen Apache/Boost noise. | **Record selection of `MIT`** for both 8.0.0 and 8.1.0 (or `Apache-2.0` if an explicit patent grant is preferred). Lowest friction; clears immediately under existing `licenses/allowed.json`. |
| **P2** | **LLVM Exception + LLVH sub-components** (`ndk-libcxx-llvm-exception`, `hermes-llvh`) | NDK `27.1.12297006` (`r27b`) `libc++_shared.so` & Fresco `libc++_static`; Hermes `LLVH` (LLVM `c179d7b0...` + v9.0.1 `c1a0a213...`) | **#1836 bundled-component review** (`Apache-2.0 WITH LLVM-exception` + legacy `NCSA` + `ConvertUTF` Unicode + `BSD-3-Clause` regex) | **2 critical defects:** (1) `texts/ndk-cxx-system-NOTICE.txt` is the **wrong file** (`sources/cxx-stl/system/NOTICE` BSD-2-Clause + HP/SGI instead of LLVM `libc++`/`libc++abi` from `NOTICE.toolchain`); (2) Hermes `LLVH` compiles `ConvertUTF.cpp` (Unicode 2001–2004), `regcomp.c`/`regexec.c` (BSD-3-Clause Henry Spencer/UC Regents), and `MD5.cpp` (Solar Designer), **none of which are in `notices/texts/`**. | **Approve scoped `Apache-2.0 WITH LLVM-exception` + legacy `NCSA`** for exact NDK `r27b` `libc++` hashes and Hermes `LLVH` hash, **contingent on** replacing `ndk-cxx-system-NOTICE.txt` with NDK `libc++`/`libc++abi` notices and adding missing LLVH sub-component notices. Unavoidable on Android NDK + Hermes. |
| **P3** | **Dragonbox** (`hermes-dragonbox`) | `jk-jeon/dragonbox` commit `beeeef91cf6fef89a4d4ba5e95d47ca64ccb3a44` in `libhermesvm.so` | **#1836 bundled-component review** (reuses P2's `Apache-2.0 WITH LLVM-exception`) | `texts/dragonbox-NOTICE.txt` contains only the 16-line header comment referencing external `LICENSE-Apache` / `LICENSE-Boost`; full `LICENSE-Apache2-LLVM` is not attached to Dragonbox's notice section. | **Select `Apache-2.0 WITH LLVM-exception`** (matching P2 and iOS pilot; includes Apache-2.0 §3 patent grant and decouples Dragonbox from BSL-1.0). Attach upstream `LICENSE-Apache2-LLVM` to Dragonbox's notice entry. |
| **P4** | **Boost (`BSL-1.0`)** (`reactnative-boost-headers`, `hermes-boost-context`) | **1.83.0** headers in `libreactnative.so` (60 compiled, 2,142 prefab); **1.86.0** Context (`hoost_*`) in `libhermesvm.so` | **#1836 bundled-component review** (`BSL-1.0`) | No binary notice violation (BSL-1.0 exempts machine-executable object code generated by a source language processor; `boost-BSL-1.0.txt` is already packaged as hygiene). `libappmodules.so` compiler depfiles were not audited in this checkout. | **Approve scoped `BSL-1.0` for React Native 1.83.0 headers** (practically inseparable from Folly). **Branch decision for Hermes 1.86.0 `hoost`:** approve under the same scoped BSL-1.0 review to avoid maintaining a private Android Hermes fork, **or** rebuild `hermes-android` with `-DHERMES_ALLOW_BOOST_CONTEXT=0` and re-audit. |
| **P5** | **Lucent `dtoa`** (`hermes-lucent-dtoa`) | Netlib `dtoa.c` (1991, 2000, 2001) + `g_fmt.c` (1991, 1996) + `dtoa.inc` in `libhermesvm.so` | **#1836 bundled-component review** (`dtoa` permissive) | **Missing supporting-documentation obligation:** Both notices require reproduction *"in all copies of any software ... **and in all copies of the supporting documentation**."* Currently packaged only in unviewed `assets/THIRD-PARTY-NOTICES.txt`. | **Approve scoped `dtoa` terms** for exact `libhermesvm.so` hashes, **contingent on** adding an in-app third-party notices viewer and including both Lucent notices in Android user/release supporting documentation. |
| **P6** | **IJG + BSD-3-Clause + Zlib (`libjpeg-turbo`)** (`fresco-libjpeg-turbo-ijg`) | `libjpeg-turbo` **2.1.5.1** (`build 20240418`) in Fresco `libnative-imagetranscoder.so` | **#1836 bundled-component review** (`IJG`, `Zlib`; `BSD-3-Clause` already allowed) | **2 critical gaps:** (1) On `arm64-v8a` and `armeabi-v7a`, Fresco compiles **15 Arm NEON SIMD files** (`-DNEON_INTRINSICS=1`) under the **`Zlib` license**, which is **not** on `licenses/allowed.json`, `pending-reviews.json`, `notices/manifest.json`, or the SBOM; (2) `README.ijg` clause (2) requires *"accompanying documentation"* to state *"this software is based in part on the work of the Independent JPEG Group"* — currently only in unviewed `assets/THIRD-PARTY-NOTICES.txt`. | **Approve scoped `IJG` + `Zlib` (SIMD)** alongside `BSD-3-Clause` for Fresco 3.7.0 `libnative-imagetranscoder.so`, **contingent on** adding the IJG acknowledgment to user-facing accompanying documentation / in-app notices screen and recording `Zlib` in `notices/` and the SBOM. |

---

## Missing Obligations & Packaging Defects Summary

Before any maintainer sign-off closes preflight items, these concrete engineering fixes are required in a separate packaging PR (not applied here):

1. **Wrong NDK notice file (`client/android/notices/texts/ndk-cxx-system-NOTICE.txt`):** Currently copies `NDK 27.1.12297006 sources/cxx-stl/system/NOTICE` (legacy AOSP BSD-2-Clause + 1994 HP / 1996–1997 SGI STL notice). It contains **no** LLVM `Apache-2.0 WITH LLVM-exception` text and **no** `libc++` / `libc++abi` attribution. Because `libc++_shared.so` ships as a standalone shared library (not embedded into object form of DroverHand source code), Apache-2.0 §4(a) requires shipping its actual license text from `NDK 27.1.12297006 NOTICE.toolchain` (`libc++` and `libc++abi` sections).
2. **Missing LLVH embedded third-party notices:** Unstripped `libhermesvm.so` across all 4 ABIs compiles three third-party sub-components under `external/llvh/lib/Support/` whose notices are absent from `client/android/notices/`:
   - `ConvertUTF.cpp` / `ConvertUTF.h` (Unicode, Inc. 2001–2004 — requires *"as long as this notice remains attached"*)
   - `regcomp.c`, `regerror.c`, `regexec.c`, `regfree.c` (Henry Spencer / UC Regents 1992–1994 `BSD-3-Clause` — requires binary redistribution notice in documentation/materials)
   - `MD5.cpp` (Solar Designer 2001 Public Domain / permissive fallback) and `SHA1.cpp` (Public Domain / UIUC wrapper)
3. **Undisclosed `Zlib`-licensed ARM NEON SIMD in Fresco `libnative-imagetranscoder.so`:** Fresco's `Android.mk` compiles 15 `libjpeg-turbo` Arm NEON SIMD files on `arm64-v8a` and `armeabi-v7a` (`JSIMD_FORCENEON`, `JSIMD_FASTLD3` verified in shipped `.so` files). Those files are under the **Zlib License**, which is outside `licenses/allowed.json` and missing from `pending-reviews.json`, `notices/manifest.json`, and `android_release.py` SBOM (`IJG AND BSD-3-Clause`).
4. **Missing user-facing supporting documentation surface (`dtoa`, `g_fmt`, `IJG`, `NCSA`, `BSD-3-Clause`):** `assets/THIRD-PARTY-NOTICES.txt` is currently packaged inside the APK/AAB with no in-app notices screen (`REMAINING-DECISIONS.md` §5) and no user-facing release documentation carrying the mandatory supporting-documentation texts for Lucent `dtoa.c` / `g_fmt.c` and IJG `README.ijg` clause (2).
5. **Dragonbox notice completeness:** `texts/dragonbox-NOTICE.txt` is only the 16-line header comment pointing to `LICENSE-Apache` / `LICENSE-Boost`. Once maintainers select `Apache-2.0 WITH LLVM-exception`, vendor upstream `jk-jeon/dragonbox` `LICENSE-Apache2-LLVM` (`9e45e856bedccee9f67254082ca11851d954de2fed7448c4bed19ad9aab99a91`) directly in Dragonbox's notice section.
6. **Fresco static `libc++` (`APP_STL := c++_static`) not reflected in `ndk-libcxx-llvm-exception`:** `libnative-imagetranscoder.so` (as well as `libimagepipeline.so` and `libnative-filters.so`) statically links NDK LLVM `libc++` (`_ZNSt6__ndk122__libcpp_verbose_abortEPKcz` verified across all 4 ABIs). Scope the LLVM-exception decision to cover both `libc++_shared.so` and Fresco's statically linked `libc++`.

---

## Shipped Artifact & Multi-ABI Cryptographic Inventory

All hashes verified offline against cached release AARs matching [`expected-release-artifacts.sha256`](expected-release-artifacts.sha256) via [`review/verify-permissive-evidence.py`](review/verify-permissive-evidence.py).

### Parent Release AARs

| Maven Coordinate | Release AAR File | Bytes | SHA-256 | License Files Inside AAR |
| --- | --- | ---: | --- | --- |
| `com.facebook.react:react-android:0.88.2` | `react-android-0.88.2-release.aar` | 171,569,627 | `4713ca60c27a9c80dc0c6205074983c33fc167a28636733b88aca1fa6b47a08e` | **0** |
| `com.facebook.hermes:hermes-android:260318099.0.5` | `hermes-android-260318099.0.5-release.aar` | 85,447,790 | `1c171d2ace4057127a91ee543c3fd17206fce5053c2ea85aa9376473f1e200eb` | **0** |
| `com.facebook.fresco:nativeimagetranscoder:3.7.0` | `nativeimagetranscoder-3.7.0.aar` | 836,350 | `18413e990db85ee7446082bdc6ed94c4d00deb8150a77d62386ebabcff9a41a0` | **0** |

### Shipped Multi-ABI Native Libraries (`.so`) Covered by This Packet

| Library | ABI | Bytes | Shipped Stripped `.so` SHA-256 | Notes / ELF Build ID |
| --- | --- | ---: | --- | --- |
| `libc++_shared.so` (`react-android`) | `arm64-v8a` | 1,292,904 | `3e852764502d06e0cf1080d532ae7c608b7649d946a3a9d7e84e3d4b7d683214` | Build ID `6783a7f3a0d9c67c55a74cadc441ed55aaa493da` (= NDK `27.1.12297006`) |
| `libc++_shared.so` (`react-android`) | `armeabi-v7a` | 872,872 | `84e7d99b7b6df960b37c28e43808cc5c2c62d1bb9449e27683fc53309dea5b6c` | Build ID `b173eb5eb81feab46ad25ecced0664b7da0ada0b` (= NDK `27.1.12297006`) |
| `libc++_shared.so` (`react-android`) | `x86` | 1,254,988 | `3bd6a3c5d1baa1fac3bdd8452ccc403fd1b464b3f80eb9fa207df5ec2d565129` | Build ID `7aea7e5e26c88ba854ff9e8e2a73b2ef125b18d0` (= NDK `27.1.12297006`) |
| `libc++_shared.so` (`react-android`) | `x86_64` | 1,252,080 | `0a2c7afa35b183fdd5a3cb20e2080ad54cbea06c2a4f0bc8f122cb7d1e9e0b9f` | Build ID `734ab2eaa203afbb89147d313e46146617bd1a2c` (= NDK `27.1.12297006`) |
| `libreactnative.so` (`react-android`) | `arm64-v8a` | 7,048,656 | `a9713a254fad7c00a1925d33daf76bbb1676cae69f997b4144a257696c498f77` | Unstripped prefab SHA-256 `7215c3a3c0b1270e9bbe50d0075b1e21f5f1d421edcb6059e40038b7395549cd` |
| `libreactnative.so` (`react-android`) | `armeabi-v7a` | 4,980,952 | `4094c78d49bf6ccabdc906317a8e467bb54684cb831f980f0d0a76bd5dfdf032` | `fast_float` + `boost_1_83_0` confirmed |
| `libreactnative.so` (`react-android`) | `x86` | 7,536,888 | `ac7c281bead9493f82c2cbce40390a40365a37efcd42e74f0b146c44ecc22ed6` | `fast_float` + `boost_1_83_0` confirmed |
| `libreactnative.so` (`react-android`) | `x86_64` | 7,257,768 | `5af6459f3fe1c95e589dbfeb2a3d5a66e4769bf264f34f3d8cf7b9a35a61fd19` | `fast_float` + `boost_1_83_0` confirmed |
| `libhermesvm.so` (`hermes-android`) | `arm64-v8a` | 2,705,536 | `692e6644a32faead01e1a06b8b95d49b1c77c0b7e687e8cf09c26f46ff8bf55d` | Unstripped prefab SHA-256 `920dc4e880be7f896425550f0e3b0e5ea8dd5417455eb81c852c0b0ebf2d925e` |
| `libhermesvm.so` (`hermes-android`) | `armeabi-v7a` | 1,883,936 | `1ef05e2badecc3a6bf9aeba0febe201a5f916a7d8a6b1cd0ac20bdc2cb4be50b` | `hoost_*`, `LLVM ERROR`, `fast_float`, `dragonbox`, `dtoa`, `llvh` confirmed |
| `libhermesvm.so` (`hermes-android`) | `x86` | 3,270,440 | `ecc613baa55e9d954eefc63aa9a4cb2579daa4fb1fbd2eea5dda416e9fe723d6` | `hoost_*`, `LLVM ERROR`, `fast_float`, `dragonbox`, `dtoa`, `llvh` confirmed |
| `libhermesvm.so` (`hermes-android`) | `x86_64` | 2,832,176 | `aaff59d9a36ed9aeb933186c24ae1bfd0db65cdf7a63c26c53709485662b643f` | `hoost_*`, `LLVM ERROR`, `fast_float`, `dragonbox`, `dtoa`, `llvh` confirmed |
| `libnative-imagetranscoder.so` (`fresco`) | `arm64-v8a` | 585,376 | `2aed28298a25afd52ac670cf9682398c6c7ba42a57195c01efd565e7ddfe17ca` | `libjpeg-turbo 2.1.5.1` + Arm NEON SIMD (`Zlib`) + `c++_static` |
| `libnative-imagetranscoder.so` (`fresco`) | `armeabi-v7a` | 341,072 | `40905f1c50315f66362a8e10e2ac19d1df62c3f1800bc2ee639047d09c9f1bd9` | `libjpeg-turbo 2.1.5.1` + Arm NEON SIMD (`Zlib`) + `c++_static` |
| `libnative-imagetranscoder.so` (`fresco`) | `x86` | 664,736 | `943c8757e57f59556027d460c0e86738d5969794db905febbe4926fd1d3fa663` | `libjpeg-turbo 2.1.5.1` (`jsimd_none.c`) + `c++_static` |
| `libnative-imagetranscoder.so` (`fresco`) | `x86_64` | 720,432 | `f6b92ad7f1c30973f40704c46987504757c3d079c7f4ace6efc8b318dd9c22f3` | `libjpeg-turbo 2.1.5.1` (`jsimd_none.c`) + `c++_static` |

### Vendored Notice Text Mapping (`client/android/notices/texts/`) vs. Authoritative Upstream

| Vendored File | Local SHA-256 | Authoritative Upstream Source | Upstream Match |
| --- | --- | --- | --- |
| `texts/fastfloat-LICENSE-MIT.txt` | `e562f3f974ced7e69dd1db77b820b36bcf8f30377f1aa105723fba449c53c4e6` | [`fastfloat/fast_float@v8.0.0`](https://github.com/fastfloat/fast_float/blob/v8.0.0/LICENSE-MIT) & [`@v8.1.0`](https://github.com/fastfloat/fast_float/blob/v8.1.0/LICENSE-MIT) | **Exact SHA-256 match (both tags)** |
| `texts/fastfloat-LICENSE-APACHE.txt` | `097a889aa954d04e088b790b10a4014d6189561d0a6013935a73ce3d4ddaaf06` | [`fastfloat/fast_float@v8.0.0`](https://github.com/fastfloat/fast_float/blob/v8.0.0/LICENSE-APACHE) & [`@v8.1.0`](https://github.com/fastfloat/fast_float/blob/v8.1.0/LICENSE-APACHE) | **Exact SHA-256 match (both tags)** |
| `texts/fastfloat-LICENSE-BOOST.txt` | `8d8291caf1cee26d23acf3eb67c9f9a2d58f1c681b16a4fbe8cbfb9e3c0b5a9b` | [`fastfloat/fast_float@v8.0.0`](https://github.com/fastfloat/fast_float/blob/v8.0.0/LICENSE-BOOST) & [`@v8.1.0`](https://github.com/fastfloat/fast_float/blob/v8.1.0/LICENSE-BOOST) | **Exact SHA-256 match (both tags)** |
| `texts/llvh-LICENSE.txt` | `8d85c1057d742e597985c7d4e6320b015a9139385cff4cbae06ffc0ebe89afee` | [`facebook/hermes@hermes-v260318099.0.5/external/llvh/LICENSE.txt`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/llvh/LICENSE.txt) | **Exact SHA-256 match** (missing sub-component notices inside `llvh/lib/Support/`) |
| `texts/ndk-cxx-system-NOTICE.txt` | `e33f24b134f489859a8d71d0cf28f6561c5c03d4ccb6f92ae0c6fa4c31323712` | Local NDK `27.1.12297006/sources/cxx-stl/system/NOTICE` | **DEFECT: wrong file** — legacy AOSP system STL notice, NOT LLVM `libc++` / `libc++abi` |
| `texts/dragonbox-NOTICE.txt` | `e8e65ed24ea27ce2b6740f1c2f83c17486a823f662afa0a6a2ad52946418c9ff` | [`facebook/hermes@hermes-v260318099.0.5/external/dragonbox/dragonbox/dragonbox.h`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/dragonbox/dragonbox/dragonbox.h) lines 1–16 | **Exact substring match** (incomplete: missing full `LICENSE-Apache2-LLVM` text) |
| `texts/boost-BSL-1.0.txt` | `c9bff75738922193e67fa726fa225535870d2aa1059f91452c411736284ad566` | [`facebook/hermes@hermes-v260318099.0.5/external/boost/boost_1_86_0/LICENSE_1_0.txt`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/boost/boost_1_86_0/LICENSE_1_0.txt) & `boost.org/LICENSE_1_0.txt` | **Exact SHA-256 match** |
| `texts/dtoa-NOTICE.txt` | `d04360743ae3338bb08ab2106b51e24309e3ca4b1c6b1186139531ade351b7e3` | [`facebook/hermes@hermes-v260318099.0.5/external/dtoa/dtoa.c`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/dtoa/dtoa.c) lines 1–18 | **Exact substring match** (missing supporting-doc surface) |
| `texts/gfmt-NOTICE.txt` | `e2cc16ec0bf4b3529332893608c3e347d3defb958e9f30d14cd3d815519b524b` | [`facebook/hermes@hermes-v260318099.0.5/external/dtoa/g_fmt.c`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/dtoa/g_fmt.c) lines 1–18 | **Exact substring match** (missing supporting-doc surface) |
| `texts/libjpeg-turbo-LICENSE.md` | `60c756742db3ad1913304e8b13f0e86e22e51adb50cc0b3333c163f7e45ceec1` | [`libjpeg-turbo/libjpeg-turbo@2.1.5.1/LICENSE.md`](https://github.com/libjpeg-turbo/libjpeg-turbo/blob/2.1.5.1/LICENSE.md) | **Exact SHA-256 match** |
| `texts/ijg-README` | `4b7b9f8c03bb8d60270dfd12684e70ab21e4abfd27e73905cd1a7c4cae6f5cdb` | [`libjpeg-turbo/libjpeg-turbo@2.1.5.1/README.ijg`](https://github.com/libjpeg-turbo/libjpeg-turbo/blob/2.1.5.1/README.ijg) | **Exact SHA-256 match** (missing accompanying-doc surface + missing `Zlib` SIMD notice) |

---

## Detailed Component Dossiers

### 1. `fast_float` — MIT Option & Exact Versions (Priority 1)

- **Pending review ID:** `fast-float-boost-option`
- **Shipped versions & exact upstream commits:**
  1. **React Native `0.88.2` (`libreactnative.so`, all 4 ABIs):** `fast_float` **8.0.0** — pinned as `fastFloat = "8.0.0"` in [`facebook/react-native@v0.88.2/packages/react-native/gradle/libs.versions.toml`](https://github.com/facebook/react-native/blob/v0.88.2/packages/react-native/gradle/libs.versions.toml), downloaded from `https://github.com/fastfloat/fast_float/archive/v8.0.0.tar.gz` (tag commit `77cc847c842c49e7e3477c1e95da2b6540166d66`). Compiled into `libreactnative.so` via Folly `Conv.cpp` (symbols `fast_float_from_chars` and `pow5_tables` survive stripping in all 4 ABIs; 194 `fast_float` matches in unstripped arm64 `libreactnative.so`). The AAR also bundles 9 multi-header files under `prefab/modules/reactnative/include/fast_float/` (build-time only; not packaged into the APK/AAB).
  2. **Hermes `260318099.0.5` (`libhermesvm.so`, all 4 ABIs):** `fast_float` **8.1.0** — vendored single-header [`external/fast_float/fast_float/fast_float.h`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/fast_float/fast_float/fast_float.h) (157,636 bytes, SHA-256 `bfa4f3e3ee72e10d833533ffffdbcff19e9f49e89ae98d95c9b03e1610253169`), downloaded 2025-11-05 from release tag `v8.1.0` (commit `88b1e5321c6918cbe091afd76728296290668403`, recorded in [`external/fast_float/README.md`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/fast_float/README.md)). Compiled into `libhermesvm.so` via `lib/Support/FastStrToDouble.cpp` (162 `fast_float` matches in unstripped arm64 `libhermesvm.so`; present in all 4 ABIs).
- **Authoritative license expression:** `Apache-2.0 OR MIT OR BSL-1.0` (triple-licensed at the user's choice in `README.md` of both `v8.0.0` and `v8.1.0`, and at lines 22–92 of Hermes's single-header `fast_float.h`). All three license files (`LICENSE-MIT`, `LICENSE-APACHE`, `LICENSE-BOOST`) are byte-for-byte identical between `v8.0.0` and `v8.1.0` and match `client/android/notices/texts/fastfloat-LICENSE-*.txt`.
- **Wuffs attribution check:** `README.md` notes that `fast_float` includes code adapted from Google Wuffs (which upstream is dual `Apache-2.0 OR MIT`) and states that all contributions are triple-licensed under `Apache-2.0 OR MIT OR BSL-1.0`. No separate Wuffs copyright or NOTICE header appears inside `fast_float.h` or `include/fast_float/*.h`.
- **Obligations under `MIT` (recommended):**
  - Include the copyright notice (`Copyright (c) 2021 The fast_float authors`) and permission notice in all copies or substantial portions of the Software. Already satisfied by `texts/fastfloat-LICENSE-MIT.txt` in `THIRD-PARTY-NOTICES.txt`.
  - No patent-termination clause and no separate NOTICE file obligation. (If maintainers prefer an explicit patent grant, `Apache-2.0` is also on `licenses/allowed.json` and already vendored in `texts/fastfloat-LICENSE-APACHE.txt`.)
- **Missing obligations / packaging cleanup:** None blocking. Once maintainers record `MIT`, a follow-up packaging PR can update the CycloneDX SBOM from `Apache-2.0 OR MIT OR BSL-1.0` to `MIT` (recording upstream triple-license provenance) and omit the unchosen `fastfloat-LICENSE-BOOST.txt` / `fastfloat-LICENSE-APACHE.txt` from the packaged notice output.
- **Proposed scoped decision:** Record selection of **`MIT`** for `fast_float` `8.0.0` (in `react-android` `0.88.2`) and `8.1.0` (in `hermes-android` `260318099.0.5`). Because `MIT` is already on [`licenses/allowed.json`](../../../licenses/allowed.json), this requires **no policy exception or allowlist change**.
- **Recheck triggers:** Any change to React Native's `fastFloat` version, Hermes's `external/fast_float/` hash, or upstream `fast_float` license files.

---

### 2. LLVM Exception & NDK C++ Runtime (`libc++` and Hermes `LLVH`) (Priority 2)

- **Pending review IDs:** `ndk-libcxx-llvm-exception`, `hermes-llvh`
- **Two distinct shipped sources:**
  1. **Android NDK `27.1.12297006` (`r27b`) LLVM `libc++` / `libc++abi`:**
     - **Standalone shared library:** `jni/*/libc++_shared.so` inside `react-android-0.88.2-release.aar`. Every ABI's ELF `.note.gnu.build-id` matches local NDK `27.1.12297006` (`r27b`, Clang `18.0.2`, `r522817b`, LLVM commit `d8003a456d14a3deb8054cdaa529ffbf02d9b262`) **4-for-4** (`arm64-v8a`: `6783a7f3...`, `armeabi-v7a`: `b173eb5e...`, `x86`: `7aea7e5e...`, `x86_64`: `734ab2ea...`). Dynamically linked (`NEEDED`) by `libreactnative.so`, `libhermesvm.so`, `libjsi.so`, `libfbjni.so`, `libhermestooling.so`, and locally built `libappmodules.so` (`-DANDROID_STL=c++_shared`).
     - **Statically linked in Fresco:** Fresco 3.7.0 `native-imagetranscoder/src/main/jni/Application.mk` sets `APP_STL := c++_static`. Verified in `libnative-imagetranscoder.so` (`NEEDED` excludes `libc++_shared.so`, dynamic symbol `_ZNSt6__ndk122__libcpp_verbose_abortEPKcz` is exported across all 4 ABIs).
     - **Authoritative license text:** In local `NDK 27.1.12297006/NOTICE.toolchain`, both `libc++` (lines 2461–2745) and `libc++abi` (lines 2773–3058) carry:
       - **`Apache-2.0 WITH LLVM-exception`** (current LLVM Project license), AND
       - **Legacy LLVM dual license** (`NCSA OR MIT`, `Copyright (c) 2009-2019 by the contributors listed in CREDITS.TXT` / `Copyright (c) 2009-2014 by the contributors listed in CREDITS.TXT`), stating *"As a user of this code you may choose to use it under either license."*
  2. **Hermes `LLVH Support` (`external/llvh/` in `hermes-v260318099.0.5`, compiled into `libhermesvm.so`, all 4 ABIs):**
     - **Origin:** [`external/llvh/README.md`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/llvh/README.md) documents that `external/llvh` was forked from `llvm-mirror/llvm.git` commit `c179d7b006348005d2da228aed4c3c251590baa3` (pre-2019 LLVM) plus `Support/JSON` and `Support/ToolOutputFile` imported from LLVM `v9.0.1` (`c1a0a213378a458fbea1a5c77b315c7dce08fd05`). Stripped `libhermesvm.so` retains `LLVM ERROR: ` strings in all 4 ABIs; unstripped `arm64-v8a` `libhermesvm.so` references **182** `external/llvh/` source/header paths.
     - **Multi-stratum file-level licensing verified in `hermes-v260318099.0.5`:**
       - `external/llvh/LICENSE.txt` (SHA-256 `8d85c105...`, exact match to `texts/llvh-LICENSE.txt`): carries **both** `Apache-2.0 WITH LLVM-exception` and Legacy `University of Illinois/NCSA Open Source License` (`Copyright (c) 2003-2019 University of Illinois at Urbana-Champaign`).
       - `external/llvh/lib/Support/JSON.cpp` and `ToolOutputFile.cpp` (LLVM 9.0.1 imports): `SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception`.
       - Core `external/llvh/lib/Support/` and `include/llvh/` files (`SmallVector.cpp`, `ErrorHandling.cpp`, `SmallVector.h`, `MathExtras.h`, etc.): file headers still read *"This file is distributed under the University of Illinois Open Source License. See LICENSE.TXT for details."*
       - **Newly identified embedded third-party files compiled into `libhermesvm.so` across all 4 ABIs:**
         - [`external/llvh/lib/Support/ConvertUTF.cpp`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/llvh/lib/Support/ConvertUTF.cpp) & `ConvertUTF.h`: **Unicode, Inc. (2001–2004)** permissive license (*"as long as this notice remains attached"*).
         - [`external/llvh/lib/Support/regcomp.c`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/llvh/lib/Support/regcomp.c), `regerror.c`, `regexec.c`, `regfree.c`: **Henry Spencer / Regents of the University of California (1992–1994)** `BSD-3-Clause` (*"Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the following disclaimer in the documentation and/or other materials provided with the distribution."*).
         - [`external/llvh/lib/Support/MD5.cpp`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/llvh/lib/Support/MD5.cpp): **Solar Designer / Alexander Peslyak (2001)** Public Domain with minimal permissive fallback (*"Redistribution and use in source and binary forms, with or without modification, are permitted. There's ABSOLUTELY NO WARRANTY, express or implied."*).
         - [`external/llvh/lib/Support/SHA1.cpp`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/llvh/lib/Support/SHA1.cpp): Public Domain (`liboauth`/`NetBSD`) wrapped under UIUC/LLVM header.
- **Exact legal/notice obligations:**
  - **LLVM Exception clause (critical distinction for standalone `.so`):** *"As an exception, if, as a result of your compiling your source code, portions of this Software are embedded into an Object form of such source code, you may redistribute such embedded portions in such Object form without complying with the conditions of Sections 4(a), 4(b) and 4(d) of the License."*
    - For `libc++_shared.so`: it is redistributed as a **standalone prebuilt shared library**, NOT embedded into object form of DroverHand's own compiled source code. Therefore Apache-2.0 **§4(a)** (give recipients a copy of the License) and **§4(d)** (reproduce NOTICE attributions, if any) **still apply**. (The GPLv2 compatibility paragraph of the LLVM Exception is not triggered by DroverHand's non-GPLv2 app.)
    - For `LLVH`: compiled into prebuilt `libhermesvm.so`; shipping full `llvh-LICENSE.txt` satisfies Apache-2.0 §4(a) and legacy `NCSA` binary redistribution clauses regardless of whether the LLVM Exception applies.
  - **Legacy `NCSA` binary clause:** Reproduce copyright notice, conditions, and disclaimers in documentation and/or other materials provided with distribution; no endorsement using LLVM Team / UIUC names.
  - **Apache-2.0 §3 patent grant:** Includes standard Apache-2.0 patent grant with defensive termination on patent litigation alleging the Work infringes.
- **Missing obligations / defects found:**
  1. **Critical defect:** `client/android/notices/texts/ndk-cxx-system-NOTICE.txt` is copied from `NDK 27.1.12297006/sources/cxx-stl/system/NOTICE` (AOSP BSD-2-Clause + HP/SGI), **not** LLVM `libc++` / `libc++abi`. Replace it in a follow-up packaging PR with the exact `libc++` / `libc++abi` license text from `NDK 27.1.12297006/NOTICE.toolchain` (selecting `MIT` for any legacy pre-2019 dual-licensed portions, plus `Apache-2.0 WITH LLVM-exception`).
  2. **Missing LLVH sub-component notices:** Add exact notices from `hermes-v260318099.0.5` for `ConvertUTF.cpp` (Unicode 2001–2004), `regcomp.c` (BSD-3-Clause Henry Spencer / UC Regents), and `MD5.cpp` (Solar Designer) to `client/android/notices/texts/` and the SBOM.
  3. **Fresco `c++_static` omission:** Record Fresco's static `libc++` linkage under the same NDK LLVM-exception scope.
- **Proposed scoped decision:** Under the proposed #1836 bundled-component review process, approve **`Apache-2.0 WITH LLVM-exception`** (and legacy **`NCSA`** for Hermes `LLVH`, plus existing Unicode/BSD-3-Clause/Solar-Designer sub-component notices) strictly scoped to:
  - NDK `27.1.12297006` `libc++_shared.so` (4 pinned ABI hashes/Build IDs) and Fresco 3.7.0 `c++_static`, and
  - `hermes-android` `260318099.0.5` `libhermesvm.so` (4 pinned ABI hashes),
  **contingent on** fixing the wrong NDK notice file and adding the missing LLVH sub-component notices. Removal is impractical: every C++ Android library requires NDK `libc++`, and Hermes core VM/runtime data structures are built directly on `LLVH`.
- **Recheck triggers:** Any NDK upgrade, React Native / Fresco / Hermes AAR hash change, or upstream LLVM/LLVH license change.

---

### 3. Dragonbox (Priority 3)

- **Pending review ID:** `hermes-dragonbox`
- **Shipped version & upstream provenance:**
  - Vendored in `hermes-android` `260318099.0.5` at [`external/dragonbox/dragonbox/dragonbox.h`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/dragonbox/dragonbox/dragonbox.h) (258,193 bytes, SHA-256 `99980f60cf113d69694bbfe5b958692c22ca3517d3ebef14e7fb97c0602d3b15`).
  - Upstream source: [`jk-jeon/dragonbox`](https://github.com/jk-jeon/dragonbox/tree/beeeef91cf6fef89a4d4ba5e95d47ca64ccb3a44) commit `beeeef91cf6fef89a4d4ba5e95d47ca64ccb3a44` (downloaded 2025-12-26 per [`external/dragonbox/README.md`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/dragonbox/README.md)), with one Meta MSVC template patch (`patches/msvc-is-in-range-wrapper.patch`; unused on Android Clang).
  - Compiled into `libhermesvm.so` across all 4 ABIs via `lib/Support/FastDoubleToDecimal.cpp` (`jkj::dragonbox::to_decimal`, 121 `dragonbox` matches in unstripped arm64 `libhermesvm.so`). Header-only; no Dragonbox headers ship in the APK/AAB.
- **Authoritative license expression:** `Apache-2.0 WITH LLVM-exception OR BSL-1.0` (`Copyright 2020-2025 Junekey Jeon`).
  - Upstream [`LICENSE-Apache2-LLVM`](https://github.com/jk-jeon/dragonbox/blob/beeeef91cf6fef89a4d4ba5e95d47ca64ccb3a44/LICENSE-Apache2-LLVM): 12,262 bytes, SHA-256 `9e45e856bedccee9f67254082ca11851d954de2fed7448c4bed19ad9aab99a91`.
  - Upstream [`LICENSE-Boost`](https://github.com/jk-jeon/dragonbox/blob/beeeef91cf6fef89a4d4ba5e95d47ca64ccb3a44/LICENSE-Boost): 1,338 bytes, SHA-256 `c9bff75738922193e67fa726fa225535870d2aa1059f91452c411736284ad566`.
- **Option comparison & obligations:**
  - **Option A — `Apache-2.0 WITH LLVM-exception` (recommended):** Matches P2 (`libc++` and `LLVH`) and the iOS pilot recommendation (`docs/architecture/ios-pilot-license-review.md`). Provides an explicit Apache-2.0 §3 patent grant (BSL-1.0 has no explicit patent clause). Because Dragonbox is compiled from headers into `libhermesvm.so`, preserving `Copyright 2020-2025 Junekey Jeon` plus full `LICENSE-Apache2-LLVM` in packaged notices satisfies Apache-2.0 §4(a) even conservatively without relying on the LLVM exception.
  - **Option B — `BSL-1.0`:** Machine-executable object code generated by a source language processor is exempt from notice reproduction, and shares terms with Boost if Boost is approved. Offers no explicit patent grant.
- **Missing obligations / defects found:** `texts/dragonbox-NOTICE.txt` (682 bytes, SHA-256 `e8e65ed2...`) contains only the 16-line header comment pointing to `LICENSE-Apache` / `LICENSE-Boost` without attaching the selected full license text directly under Dragonbox's section. Add `LICENSE-Apache2-LLVM` (or explicitly cross-reference a shared canonical `Apache-2.0 WITH LLVM-exception` text) when recording selection.
- **Proposed scoped decision:** Select **`Apache-2.0 WITH LLVM-exception`** for Dragonbox `beeeef91cf6fef89a4d4ba5e95d47ca64ccb3a44` in `hermes-android` `260318099.0.5` (`libhermesvm.so`, 4 pinned ABI hashes), under the same #1836 bundled-component review as P2, contingent on attaching full `LICENSE-Apache2-LLVM` in packaged notices.
- **Recheck triggers:** Hermes version or `libhermesvm.so` hash change, or change to `external/dragonbox/` commit/license.

---

### 4. Boost Headers (React Native 1.83.0) & Boost.Context (Hermes 1.86.0 `hoost`) (Priority 4)

- **Pending review IDs:** `reactnative-boost-headers`, `hermes-boost-context`
- **Two distinct shipped inputs:**
  1. **React Native `0.88.2` — Boost `1.83.0` headers (`reactnative-boost-headers`):**
     - Pinned as `boost="1_83_0"` in [`facebook/react-native@v0.88.2/packages/react-native/gradle/libs.versions.toml`](https://github.com/facebook/react-native/blob/v0.88.2/packages/react-native/gradle/libs.versions.toml) (`https://archives.boost.io/release/1.83.0/source/boost_1_83_0.tar.gz`).
     - **Binary evidence:** Unstripped `arm64-v8a` `libreactnative.so` references **60** compiled `boost_1_83_0/boost/*.hpp` headers (including `boost/algorithm/string/*`, `boost/intrusive/*`, `boost/type_traits/*`, `boost/cstdint.hpp`, `boost/detail/*`) used by Folly and ReactCommon; `boost_1_83_0` paths are present across all 4 ABIs.
     - **Prefab header evidence:** `react-android-0.88.2-release.aar` ships **2,142** Boost `1.83.0` header files under `prefab/modules/reactnative/include/boost/` (`boost/version.hpp`: `#define BOOST_VERSION 108300`, `#define BOOST_LIB_VERSION "1_83"`). All 2,142 files were scanned in memory; **all 2,142** reference `Boost Software License` / `www.boost.org/LICENSE_1_0.txt` (0 non-BSL exceptions). These prefab headers are build-time only and are not packaged into the APK/AAB, though locally compiled `libappmodules.so` links `ReactAndroid::reactnative` via `ReactNative-application.cmake` (compiler `.d` depfiles were not audited in this checkout; see *What Was Not Checked*).
  2. **Hermes `260318099.0.5` — Boost `1.86.0` Context (`hermes-boost-context`):**
     - Vendored partial copy of Boost `1.86.0` Context in [`facebook/hermes@hermes-v260318099.0.5/external/boost/`](https://github.com/facebook/hermes/tree/hermes-v260318099.0.5/external/boost) (`external/boost/README.md`: downloaded from `boost_1_86_0.tar.bz2`, trimmed to fiber/context, namespace and symbols renamed `boost` -> `hoost`).
     - **Binary evidence:** Stripped `libhermesvm.so` exports `hoost_make_fcontext`, `hoost_jump_fcontext`, and `hoost_ontop_fcontext` across **all 4 ABIs**. Unstripped `libhermesvm.so` includes `boost_1_86_0/hoost/context/*` C++ headers and platform GAS assembly files (`jump_arm64_aapcs_elf_gas.S`, `make_arm64_aapcs_elf_gas.S`, `ontop_arm64_aapcs_elf_gas.S`, and ABI equivalents).
     - **Important Android vs. iOS distinction:** The stock Maven `hermes-android` AAR has Boost.Context **enabled** (`HERMES_USE_BOOST_CONTEXT`). The iOS pilot disabled Boost.Context via a custom Hermes rebuild; that iOS result does **not** cover this Android binary.
- **Authoritative license text & obligations:** [`BSL-1.0`](https://www.boost.org/LICENSE_1_0.txt) (exact SHA-256 match `c9bff75738922193e67fa726fa225535870d2aa1059f91452c411736284ad566` across `boost.org`, Hermes `external/boost/boost_1_86_0/LICENSE_1_0.txt`, and `texts/boost-BSL-1.0.txt`).
  - **Binary object-code carve-out (verbatim):** *"The copyright notices in the Software and this entire statement, including the above license grant, this restriction and the following disclaimer, must be included in all copies of the Software, in whole or in part, and all derivative works of the Software, **unless such copies or derivative works are solely in the form of machine-executable object code generated by a source language processor**."*
  - Because the APK/AAB ships only compiled `.so` binaries (and no Boost source/headers), BSL-1.0 imposes **no mandatory binary notice obligation** for compiled C++ templates (and assembled `.S` object code, as an assembler is a source language processor). Keeping `texts/boost-BSL-1.0.txt` in `THIRD-PARTY-NOTICES.txt` is conservative hygiene.
  - Note: BSL-1.0 contains no explicit patent license clause (like MIT and BSD-3-Clause).
- **Missing obligations / defects found:** None for binary distribution under BSL-1.0. Before approving `reactnative-boost-headers`, optionally verify `libappmodules.so` compiler `.d` depfiles during a local Android release build to confirm whether `libappmodules.so` also inlines any Boost headers (covered by the same BSL-1.0 text if so).
- **Proposed scoped decisions:**
  - **4A (`reactnative-boost-headers`):** Approve scoped **`BSL-1.0`** under #1836 for Boost `1.83.0` headers compiled into `react-android` `0.88.2` `libreactnative.so` (4 pinned ABI hashes) and any Boost `1.83.0` prefab headers inlined into `libappmodules.so`. Removing Boost from Folly/ReactAndroid is impractical without maintaining a React Native fork.
  - **4B (`hermes-boost-context` — maintainer choice):**
    - **Option 1 (recommended if 4A is approved):** Approve scoped **`BSL-1.0`** under #1836 for Boost `1.86.0` Context (`hoost_*`) in stock `hermes-android` `260318099.0.5` `libhermesvm.so` (4 pinned ABI hashes). Avoids building, hosting, and re-auditing a private Android Hermes AAR fork on every React Native upgrade.
    - **Option 2 (minimize surface):** Rebuild `hermes-android` with `-DHERMES_ALLOW_BOOST_CONTEXT=0` (matching the iOS pilot), pin the custom AAR hash, verify `hoost_*` absence, and re-run conformance and release audits.
- **Recheck triggers:** React Native or Hermes upgrade, AAR or `.so` hash change, or adding any non-BSL Boost sub-library.

---

### 5. Lucent `dtoa` (`dtoa.c`, `g_fmt.c`, `dtoa.inc`) (Priority 5)

- **Pending review ID:** `hermes-lucent-dtoa`
- **Shipped version & upstream provenance:**
  - Vendored in `hermes-android` `260318099.0.5` under [`external/dtoa/`](https://github.com/facebook/hermes/tree/hermes-v260318099.0.5/external/dtoa), downloaded from `http://www.netlib.org/fp/` on `2016-01-18` (per `external/dtoa/README`).
  - Files compiled into `libhermesvm.so` (per `external/dtoa/CMakeLists.txt` and confirmed in unstripped `libhermesvm.so` across all 4 ABIs):
    - [`dtoa.c`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/dtoa/dtoa.c) (45,378 B, SHA-256 `1139e90061d63bfe7f499f68f487da6acc7e156e1df8fd8dafc6a239edbd9e83`) + [`dtoa.inc`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/dtoa/dtoa.inc) (16,946 B, SHA-256 `2a3468b991454e395302ecf0af53c89d073275aeaac4f5e9f0f0f24cddec4ed4`, Meta-modified split of `dtoa.c.original`): **David M. Gay / Lucent Technologies (1991, 2000, 2001)**.
    - [`g_fmt.c`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/dtoa/g_fmt.c) (2,265 B, SHA-256 `0a1f2438e3ff2c270653a3fc51b0448570fd0ea2791590678ba54500fa349f16`): **David M. Gay / Lucent Technologies (1991, 1996)**.
    - [`dtoa.h`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/dtoa/dtoa.h) & [`locks.cpp`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/dtoa/locks.cpp): Meta MIT wrapper/locking glue.
  - **Runtime usage:** Actively called by Hermes JavaScript number formatting in [`lib/VM/JSLib/Number.cpp`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/lib/VM/JSLib/Number.cpp) (`dtoa_fixedpoint`, `g_dtoa`, `g_freedtoa` for `Number.prototype.toFixed`, `toPrecision`, `toExponential`, etc.). Not dead code; cannot be stripped without rewriting Hermes JS number formatting.
- **Authoritative license text & obligations:** SPDX [`dtoa`](https://spdx.org/licenses/dtoa.html) (both `texts/dtoa-NOTICE.txt` and `texts/gfmt-NOTICE.txt` verified as exact substrings of `hermes-v260318099.0.5`).
  - **Exact binding condition (both notices):** *"Permission to use, copy, modify, and distribute this software for any purpose without fee is hereby granted, **provided that this entire notice is included in all copies of any software which is or includes a copy or modification of this software and in all copies of the supporting documentation for such software**."*
  - No explicit patent grant; standard warranty disclaimer.
- **Missing obligation (blocking compliance):**
  - Packaging `texts/dtoa-NOTICE.txt` and `texts/gfmt-NOTICE.txt` in `assets/THIRD-PARTY-NOTICES.txt` places them in the APK archive, **but does NOT satisfy** *"in all copies of the supporting documentation for such software"* while there is no in-app notices viewer and no user-facing Android documentation/release-notes page reproducing both notices.
- **Proposed scoped decision:** Under #1836, approve scoped **`dtoa`** permissive terms for `external/dtoa/{dtoa.c, dtoa.inc, g_fmt.c}` in `hermes-android` `260318099.0.5` (`libhermesvm.so`, 4 pinned ABI hashes), **contingent on**:
  1. Preserving both full verbatim notices (`1991, 2000, 2001` and `1991, 1996`) in `THIRD-PARTY-NOTICES.txt`,
  2. Exposing third-party notices in the app UI (e.g., Settings / About -> Third-Party Notices), and
  3. Including both verbatim notices in any supporting user documentation distributed for the Android app.
- **Recheck triggers:** Any Hermes upgrade or `libhermesvm.so` hash change.

---

### 6. IJG + BSD-3-Clause + Zlib (`libjpeg-turbo 2.1.5.1` in Fresco) (Priority 6)

- **Pending review ID:** `fresco-libjpeg-turbo-ijg`
- **Shipped version & upstream provenance:**
  - `com.facebook.fresco:nativeimagetranscoder:3.7.0` (`nativeimagetranscoder-3.7.0.aar`, pulled in by `react-android` `0.88.2`).
  - Fresco `v3.7.0` pins `LIBJPEG_TURBO_VERSION=2.1.5.1` in [`gradle.properties`](https://github.com/facebook/fresco/blob/v3.7.0/gradle.properties) and statically links `libfb_jpegturbo.a` (with `-Wl,--exclude-libs,libfb_jpegturbo.a`) into `libnative-imagetranscoder.so` across all 4 ABIs. (Upgrading Fresco to `3.10.0` still pins `libjpeg-turbo` `2.1.5.1`.)
  - **Binary strings verified in all 4 ABIs:** `libjpeg-turbo version 2.1.5.1 (build 20240418)` and `Copyright (C) @COPYRIGHT_YEAR@ The libjpeg-turbo Project and many others` (unexpanded CMake placeholder from Fresco's custom `jversion.h`).
  - **Exact compiled source inventory (from Fresco `v3.7.0` [`third-party/libjpeg-turbo-2.1.5.1/Android.mk`](https://github.com/facebook/fresco/blob/v3.7.0/native-imagetranscoder/src/main/jni/third-party/libjpeg-turbo-2.1.5.1/Android.mk) and [`jpeg/jpeg_codec.cpp`](https://github.com/facebook/fresco/blob/v3.7.0/native-imagetranscoder/src/main/jni/native-imagetranscoder/jpeg/jpeg_codec.cpp)):**
    1. **Core `libjpeg` API (`jaricom.c` ... `jutils.c`, `transupp.c`, `-DJPEG_LIB_VERSION=80`):** Covered by the **IJG License** ([`README.ijg`](https://github.com/libjpeg-turbo/libjpeg-turbo/blob/2.1.5.1/README.ijg), exact match `4b7b9f8c...`), plus libjpeg-turbo modifications under **Modified 3-clause BSD** ([`LICENSE.md`](https://github.com/libjpeg-turbo/libjpeg-turbo/blob/2.1.5.1/LICENSE.md), exact match `60c75674...`). Fresco does **not** compile the separate TurboJPEG API (`turbojpeg.c`).
    2. **Arm NEON SIMD extensions (15 files, `arm64-v8a` and `armeabi-v7a` ONLY):** `simd/arm/aarch64/{jsimd.c,jchuff-neon.c}` (or `aarch32/`), `simd/arm/{jccolor,jcgray,jcphuff,jcsample,jdcolor,jdmerge,jdsample,jfdctfst,jfdctint,jidctfst,jidctint,jidctred,jquanti}-neon.c` with `-DNEON_INTRINSICS=1`. Verified in shipped binaries: `arm64-v8a` contains `JSIMD_FASTLD3`, `JSIMD_FASTST3`, `JSIMD_FORCENEON`, `JSIMD_FORCENONE`, `JSIMD_NOHUFFENC`; `armeabi-v7a` contains `JSIMD_FORCENEON`, `JSIMD_FORCENONE`, `JSIMD_NOHUFFENC`; `x86` and `x86_64` compile `jsimd_none.c` (no SIMD strings). Covered by the **`Zlib` License** (verified in [`simd/arm/jccolor-neon.c`](https://github.com/libjpeg-turbo/libjpeg-turbo/blob/2.1.5.1/simd/arm/jccolor-neon.c) and [`simd/nasm/jsimdext.inc`](https://github.com/libjpeg-turbo/libjpeg-turbo/blob/2.1.5.1/simd/nasm/jsimdext.inc): Copyright Arm Limited, D. R. Commander, Pierre Ossman, Nokia, Linaro, Matthieu Darbois, MIYASAKA Masaru).
    3. **Statically linked NDK `libc++` (`APP_STL := c++_static`):** Covered under P2 (`Apache-2.0 WITH LLVM-exception`).
- **Exact legal/notice obligations:**
  - **IJG License (`README.ijg` clause (2), verbatim):** *"If only executable code is distributed, then the **accompanying documentation must state that 'this software is based in part on the work of the Independent JPEG Group'**."* Also forbids using IJG author/company names in advertising/publicity; requires product vendor to assume warranty/liability claims.
  - **Modified 3-clause BSD (`LICENSE.md`):** Keep copyright/conditions/disclaimer in documentation/materials provided with binary distribution (already packaged in `texts/libjpeg-turbo-LICENSE.md`, though Fresco omits TurboJPEG API, keeping BSD-3-Clause covers libjpeg-turbo additions conservatively).
  - **Zlib License (`LICENSE.md` & `simd/` headers):** Prohibits misrepresenting origin; requires marking altered source and preserving notice in source distributions. **No mandatory binary attribution clause** (*"an acknowledgment in the product documentation would be appreciated but is not required"*), though `Zlib` is outside `licenses/allowed.json` and must be explicitly recorded in the review and SBOM.
- **Missing obligations / defects found:**
  1. **Undisclosed `Zlib` license layer:** `Zlib` (for ARM NEON SIMD in `arm64-v8a` and `armeabi-v7a`) is missing from `pending-reviews.json`, `notices/manifest.json`, and `android_release.py`'s SBOM (`IJG AND BSD-3-Clause` should be `IJG AND BSD-3-Clause AND Zlib` for ARM ABIs).
  2. **Missing accompanying documentation surface:** The IJG sentence *"This software is based in part on the work of the Independent JPEG Group."* is present in `assets/THIRD-PARTY-NOTICES.txt` but not yet in user-visible accompanying documentation or an in-app notices screen.
- **Proposed scoped decision:** Under #1836, approve scoped **`IJG`** and **`Zlib`** (alongside already-allowed `BSD-3-Clause`) for `libjpeg-turbo` `2.1.5.1` inside Fresco `3.7.0` `libnative-imagetranscoder.so` (4 pinned ABI hashes), **contingent on**:
  1. Adding the required IJG acknowledgment to the in-app notices screen and user-facing accompanying documentation, and
  2. Recording the `Zlib` SIMD license and notice text in `client/android/notices/` and the release SBOM.
  (Dropping Fresco's JPEG transcoder or Fresco itself is a product-level image pipeline change because the shared React client uses React Native `Image` across conversation, crew, and file-preview screens.)
- **Recheck triggers:** Fresco version bump, `nativeimagetranscoder` AAR or `.so` hash change, or `LIBJPEG_TURBO_VERSION` change.

---

## Reconciliation Against `pending-reviews.json` (Full Gate Map)

All 11 existing preflight blockers remain untouched in [`../notices/pending-reviews.json`](../notices/pending-reviews.json) (`grantsApproval: false`):

| `pending-reviews.json` ID | Owner Track | Priority / Disposition in This Packet |
| --- | --- | --- |
| `fast-float-boost-option` | **This packet** | **P1** — Record `MIT` selection (already on `licenses/allowed.json`) |
| `ndk-libcxx-llvm-exception` | **This packet** | **P2** — Scoped `Apache-2.0 WITH LLVM-exception` + fix wrong `ndk-cxx-system-NOTICE.txt` + include Fresco `c++_static` |
| `hermes-llvh` | **This packet** | **P2** — Scoped `Apache-2.0 WITH LLVM-exception` + legacy `NCSA` + add missing `ConvertUTF` / `regcomp` (`BSD-3-Clause`) / `MD5` notices |
| `hermes-dragonbox` | **This packet** | **P3** — Record `Apache-2.0 WITH LLVM-exception` selection + attach `LICENSE-Apache2-LLVM` |
| `reactnative-boost-headers` | **This packet** | **P4** — Scoped `BSL-1.0` for Boost `1.83.0` headers |
| `hermes-boost-context` | **This packet** | **P4** — Scoped `BSL-1.0` for stock Hermes `1.86.0` `hoost` **or** custom Hermes rebuild without Boost.Context |
| `hermes-lucent-dtoa` | **This packet** | **P5** — Scoped `dtoa` + add supporting-documentation / in-app notice surface |
| `fresco-libjpeg-turbo-ijg` | **This packet** | **P6** — Scoped `IJG` + newly found `Zlib` (ARM NEON SIMD) + add accompanying-documentation / in-app notice surface |
| `bolts-patents-v2` | Sibling track | Out of scope here (Bolts 1.4.0 `PATENTS` v2 / MIT 1.5.0 replacement) |
| `okhttp-public-suffix-mpl` | Sibling track | Out of scope here (OkHttp `publicsuffixes.gz` MPL-2.0) |
| `hermes-zip-unproven` | Sibling track | Out of scope here (Hermes `external/zip` / `miniz` link-map verification) |

**Newly discovered gaps to track alongside the 8 items above before closing preflight:**
- `ndk-libcxx-wrong-notice-file` (packaging defect in `texts/ndk-cxx-system-NOTICE.txt`)
- `hermes-llvh-embedded-subcomponents` (`ConvertUTF.cpp` Unicode 2001–2004, `regcomp.c`/`regexec.c` BSD-3-Clause, `MD5.cpp` Solar Designer)
- `fresco-libjpeg-turbo-simd-zlib` (`Zlib`-licensed Arm NEON SIMD on `arm64-v8a` & `armeabi-v7a`)

---

## Maintainer Decision Worksheet (For Follow-Up Decision PR)

Per PR [#1837](https://github.com/Forrest-Technologies/droverhand/pull/1837) (`docs/1836-native-license-review`), approvals cannot be granted in this evidence packet and require an explicit follow-up PR approved by a maintainer other than the PR author (`steven-forresttechnologies` / `VelocityLabs`) **after** the bundled-component review policy itself is accepted for P2–P6.

| Item | Proposed Choice | Prerequisites Before Clearing Preflight Entry | Maintainer Decision (Leave Blank Here) |
| --- | --- | --- | --- |
| P1: `fast_float` 8.0.0 & 8.1.0 | Select `MIT` (allowed today) | Update SBOM + notices to record `MIT` selection | `[ ] Pending` |
| P2A: NDK `27.1.12297006` `libc++` (`libc++_shared.so` + Fresco `c++_static`) | Scoped `Apache-2.0 WITH LLVM-exception` (+ legacy `MIT`) | Policy PR #1837 merged; verify the packaged NDK toolchain notices | `[ ] Pending` |
| P2B: Hermes `LLVH` (`libhermesvm.so`) | Scoped `Apache-2.0 WITH LLVM-exception` + legacy `NCSA` + sub-components | Policy PR #1837 merged; review packaged subcomponent notices and SBOM entries | `[ ] Pending` |
| P3: Dragonbox `beeeef91...` (`libhermesvm.so`) | Select `Apache-2.0 WITH LLVM-exception` | Policy PR #1837 merged; review packaged Apache option and record selection in SBOM | `[ ] Pending` |
| P4A: React Native Boost `1.83.0` headers | Scoped `BSL-1.0` | Policy PR #1837 merged; optionally inspect `libappmodules.so` `.d` depfiles | `[ ] Pending` |
| P4B: Hermes Boost `1.86.0` Context (`hoost_*`) | Scoped `BSL-1.0` **OR** custom rebuild without Boost.Context | Maintainers choose stock vs. fork; if rebuild, re-hash and re-audit | `[ ] Pending` |
| P5: Lucent `dtoa.c` / `g_fmt.c` / `dtoa.inc` | Scoped `dtoa` | Policy PR #1837 merged; review documentation and in-app access to notices | `[ ] Pending` |
| P6: Fresco `libjpeg-turbo` `2.1.5.1` (`IJG` + `BSD-3-Clause` + `Zlib` SIMD) | Scoped `IJG` + `Zlib` (SIMD) | Policy PR #1837 merged; verify IJG documentation, Zlib notice, SBOM and in-app access | `[ ] Pending` |

---

## How to Re-Verify This Packet Offline

```sh
python3 client/android/audit/review/verify-permissive-evidence.py
python3 client/android/audit/review/verify-permissive-evidence.py --json
```

The script reads cached Gradle artifacts in memory, verifies all 3 parent AAR hashes, all 16 multi-ABI `.so` hashes, 16 selected notice hashes, multi-ABI symbol/path markers, local NDK `27.1.12297006` `libc++_shared.so` Build IDs (4-for-4 when NDK is installed), and confirms `licenses/allowed.json` and `pending-reviews.json` remain unchanged and fail-closed.

---

## What Was Not Checked

Per `AGENTS.md` §13a, the following were intentionally not run or not verified in this task:

1. **No Gradle build, APK/AAB packaging, signing, or device/emulator execution** was run (disk conservation and task scope).
2. **`libappmodules.so` compiler dependency files (`.d`)** were not inspected because `client/node_modules/` and `client/android/app/build/` are not populated in this worktree; whether `libappmodules.so` directly inlines Boost `1.83.0` or `fast_float` `8.0.0` prefab headers should be confirmed during a release build.
3. **No inspection of newer upstream releases** (`react-android` `0.89.1`, `hermes-android` `260318099.0.9`, Fresco `3.10.0`). Every finding here is pinned strictly to `react-android` `0.88.2`, `hermes-android` `260318099.0.5`, and Fresco `3.7.0`.
4. **No full transitive scan of every non-LLVH third-party file** inside `libreactnative.so` (`Folly`, `glog`, `double-conversion`, `Yoga`, `fmt`, which are already under Apache-2.0 / BSD-3-Clause / MIT; `fmt` 12.1.0 is MIT and already vendored in `texts/mit-fmt.txt`).
5. **No sibling tracks audited** (`bolts-patents-v2`, `okhttp-public-suffix-mpl`, `hermes-zip-unproven`).
6. **No legal counsel opinion** was obtained. License identifiers and obligation summaries reflect primary reading of the tagged upstream texts for maintainer review.
