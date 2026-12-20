# Apple Hermes ZIP/miniz and SocketRocket notice inspection

**Current selection.** iOS ships the stock ios-arm64 slice with Boost.Context. Catalyst uses the stock Catalyst slice. The comparison with the custom build below records the original investigation. [Current pins](pins.json) and the [preview policy](../../../docs/architecture/05-dependencies.md#apple-previews) govern packaging.

Evidence date: 2026-12-19. Command: `client/apple/audit/run.sh`. This record grants no license approval, no notice-packaging change, and no release clearance.

## Conclusions

ZIP/miniz **code and data do not ship** in the local iOS `hermesvm` slice previously used by the unsigned `ai.droverhand.client` staging app. The same absence holds for the matching local simulator slice and for the stock Hermes 260318099.0.5 ios-arm64 slice. Those linked binaries have no ZIP/miniz runtime strings, no miniz compact CRC-32 table, no ZIP/miniz symbols, and no `zip.c` debug-map object. Lucent `dtoa.c` remains in each debug map as a live control object.

ZIP/miniz **objects are compiled** for that local iOS rebuild. The matching `libhermesvm_a.a` still contains `zip.c.o` with live miniz symbols and a DWARF compile unit for `external/zip/src/zip.c`. The iPhoneOS link line force-loads that archive and passes `-dead_strip`. After that link, the ZIP object does not remain in the slice that ships.

The pinned React Native 0.88.2 Apple dependencies framework **does ship SocketRocket**. The ios-arm64 `ReactNativeDependencies` binary contains `SRWebSocket`. The resource bundle holds only `Info.plist` and `PrivacyInfo.xcprivacy`. The five public headers in the xcframework match SocketRocket tag `0.7.1` byte for byte. React Native 0.88.2 pins that version in `packages/react-native/scripts/cocoapods/helpers.rb`. The xcframework ships no SocketRocket `LICENSE` or `PATENTS` file. The staged `THIRD-PARTY-NOTICES.txt` still lists `socketrocket-notice` as pending and does not yet include the SocketRocket texts recorded here.

This inspection does not retire `hermes-zip-unproven` or `socketrocket-notice`, does not edit `pending-reviews.json`, and does not decide which texts a later notice package should carry.

## What was inspected

| Artifact | Role |
| --- | --- |
| Read-only SDK `artifacts/native-live/sdk` | Pinned React Native 0.88.2 and Hermes 260318099.0.5 Apple frameworks |
| `sdk/local/hermesvm.xcframework` ios-arm64 | Local Boost.Context-disabled iOS slice that the Apple host formerly copied |
| Same xcframework ios-arm64-simulator | Local simulator slice from the same rebuild |
| Stock `hermesvm.xcframework` ios-arm64 | Comparison slice from `hermes.tar.gz` |
| `sdk/hermes/destroot/bin/hermesc` | Positive control: host compiler that still links ZIP |
| `ReactNativeDependencies.xcframework` ios-arm64 | SocketRocket code, headers, and resource bundle |
| Staged `DroverHand.app` | Unsigned TestFlight candidate `0.1.0 (1)` |
| Rebuild tree `artifacts/native-live/scratch` | Local Hermes source, `libhermesvm_a.a`, and iPhoneOS ninja link line |

Archive SHA-256 values match `client/apple/frameworks.sha256`. The staged Hermes and ReactNativeDependencies binaries match the SDK slices byte for byte.

## Pinned identities

| Item | Value |
| --- | --- |
| React Native | 0.88.2, tag `v0.88.2`, commit `6a619b0c87067440f6641c1a81b555b157263610` |
| Hermes | `hermes-v260318099.0.5`, commit `9a115f15785851f4ff2747ebb090ddd066fc8ad2` |
| SocketRocket | 0.7.1, commit `21ac000390781823dd4bd87fdc419976e05dd7a6` |
| Local ios-arm64 `hermesvm` | SHA-256 `cfeb2bb9b95c1cc365cf09dd618244d32e54908e398029f9b2e8f94c12636ccb`, UUID `89D278D8-EC0D-3C78-A1F5-5884A6DD2A62`, 4931120 bytes |
| Local simulator `hermesvm` | SHA-256 `1b2ee3f860abde01346c1688e0d4d42992b93f9096bbe17dc6abc789887d99a9` |
| Stock ios-arm64 `hermesvm` | SHA-256 `5c91a78e33e5303f195c6879599cd1999bdf17092e8cef7d7f7eab4ebfe20bdd`, UUID `4FFF22FD-64C1-3133-AF6A-FB74C1DFFF6F` |
| ios-arm64 `ReactNativeDependencies` | SHA-256 `22714e51389ca88f44cc38ea1466e21dcb2a9f9b32123468bcd9ba615ca19c78`, UUID `76EBC8B2-984D-359D-B460-618AC9BC41C0` |
| Hermes source tarball used by the local rebuild | SHA-256 `3b40de638bb564005618d2fdadb8c0772358fc132fbf506060275fb3cb8891e3` |

Hashes for headers, notices, archives, and the rebuild objects are in [pins.json](pins.json).

## Hermes ZIP/miniz evidence

### Linked slices

The local iOS slice has no `__DWARF` segment. `dwarfdump --debug-info` is empty. The symbol table and Apple debug map remain. That is the stripped state named by `pending-reviews.json`.

On that slice, and on the simulator, stock, and staged copies:

- The seven Android ZIP/miniz control strings are absent, including `invalid zip mode` and `cannot initialize tdefl compressor`.
- The miniz compact CRC-32 table is absent.
- `nm` shows no `zip_`, `mz_`, `tdefl`, `tinfl`, or `miniz` symbols.
- The debug map names `libhermesvm_a.a(dtoa.c.o)` and does not name `zip.c.o`.

The local slice also has no `hoost_make_fcontext`. The stock ios-arm64 slice still exports that Boost.Context symbol. The current iOS app uses the stock slice and includes the Boost license.

`hermesc` is the positive control. It still contains every ZIP control string, the CRC table, miniz symbols, and a `zip.c` debug-map object. The scanner therefore detects ZIP when the code is present.

### Rebuild archive and link

The local rebuild tree is still present beside the SDK. It is not part of the repository. `tools/hermes.sh` in that tree fetched Hermes `hermes-v260318099.0.5`, checked the source tarball hash above, and built iPhoneOS and simulator frameworks with `HERMES_ALLOW_BOOST_CONTEXT=0`. The built ios-arm64 binary hash equals the SDK local slice.

For iPhoneOS:

- `CMakeCache.txt` records `CMAKE_BUILD_TYPE=MinSizeRel`, deployment target 17.0, and `HERMES_ALLOW_BOOST_CONTEXT:STRING=0`.
- `build.ninja` lists `external/zip/zip_obj` among the `hermesvm` link inputs.
- The same ninja rule links with `-force_load lib/libhermesvm_a.a` and `-Xlinker -dead_strip`.
- `libhermesvm_a.a` SHA-256 `072e68d3499b16bfd176abcd7a143d9c7beb183fe756b2bf382820e29e84a185` contains `zip.c.o` SHA-256 `48cac6476d248d1b636db7f6e90cce2372ddb94614095855a7940b18f28e241f`.
- That object still exports `_mz_crc32` and `_mz_adler32`. Its DWARF compile unit names `external/zip/src/zip.c`, producer Apple clang 21.0.0, and live `DW_AT_low_pc` values.
- The archive still contains ZIP control strings and the CRC table. The linked framework does not.

The simulator archive also contains `zip.c.o`. `commands.log` kept the simulator link line, which uses the same `-force_load` and `-dead_strip` flags. The iPhoneOS flags above come from `build_iphoneos/build.ninja`.

No separate `.dSYM` or linker map file was kept. The archive-versus-slice comparison is the substitute that stayed inside the disk budget. This inspection extracted one 260 KiB `zip.c.o` at a time and deleted that scratch afterwards.

### Upstream link evidence

Tagged files, hashes in [pins.json](pins.json), matching the earlier Android ZIP pins:

- [`external/CMakeLists.txt`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/CMakeLists.txt) always adds `external/zip`.
- [`external/zip/CMakeLists.txt`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/zip/CMakeLists.txt) builds `zip` from `src/zip.c`. miniz is included from `src/miniz.h`.
- [`lib/CompilerDriver/CMakeLists.txt`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/lib/CompilerDriver/CMakeLists.txt) links `zip` into `hermesCompilerDriver`. That is the `hermesc` path.
- [`lib/CMakeLists.txt`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/lib/CMakeLists.txt) still puts `zip_obj` into `hermesvm_a`, then links Apple `hermesvm` with `-force_load`.
- ZIP terms on this tag are [`external/zip/UNLICENSE`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/zip/UNLICENSE) and the Unlicense footer of `miniz.h`. The vendored `client/apple/notices/texts/zip-UNLICENSE.txt` matches that UNLICENSE hash.

The local rebuild source files match those tagged hashes.

## SocketRocket notice evidence

React Native 0.88.2 [`helpers.rb`](https://github.com/facebook/react-native/blob/v0.88.2/packages/react-native/scripts/cocoapods/helpers.rb) sets SocketRocket to `0.7.1`. The same file hash is present in the staged worktree `node_modules`. Hermes for that React Native tag is `hermes-v260318099.0.5`.

The SDK headers match these SocketRocket 0.7.1 files:

| Header | SHA-256 |
| --- | --- |
| `NSRunLoop+SRWebSocket.h` | `c046fcbcded60e023b76762c40ac318beb08ffeef3a8044224d5b31c5dea54a1` |
| `NSURLRequest+SRWebSocket.h` | `1977910368a8ef8d17e6d46e36b475886b2440787337f1f7a5fe17bcd211bb5e` |
| `SRSecurityPolicy.h` | `9f843dc17a09c6756ab7ea6d84ea2d2d1b5d42c5fe1875bd40a99ef8f66021ff` |
| `SRWebSocket.h` | `92fdd9c14c1c9a64fc77f8b342c53ec9ac0cb9ff6a423666e1f136b7665b50b0` |
| `SocketRocket.h` | `7b2cdbb05bb5f54b8febd7f84987e44c561949f1d1365f343c80796fe3d00086` |

Each of those headers says the source is under the BSD-style license in `LICENSE` and points to an additional patent grant in `PATENTS`. Four headers carry `Copyright 2012 Square Inc.` and `Portions Copyright (c) 2016-present, Facebook, Inc.` `SRSecurityPolicy.h` carries only the Facebook line.

The exact tag texts are recorded beside this audit:

- [evidence/socketrocket-0.7.1-LICENSE.txt](evidence/socketrocket-0.7.1-LICENSE.txt) SHA-256 `41c74b84758ab303b091b0afbf958de909559556c8f1591dc4d687ea184356ab`. The file begins `BSD License` / `For SocketRocket software` and names `Copyright (c) 2016-present, Facebook, Inc. All rights reserved.` It includes the binary-redistribution condition that requires the copyright notice, conditions, and disclaimer in documentation and/or other materials. The upstream file has no trailing newline.
- [evidence/socketrocket-0.7.1-PATENTS.txt](evidence/socketrocket-0.7.1-PATENTS.txt) SHA-256 `f610c8f07e895f2ba3063e3e1e0a81c37a636f729a55a414a81d0eafa362995e`. The file is `Additional Grant of Patent Rights Version 2` for SocketRocket software distributed by Facebook, Inc.

The ios-arm64 binary contains `SRWebSocket`, `SRWebSocket.m`, and `ReactNativeDependencies_SocketRocket`. It does not contain the version string `0.7.1` or the LICENSE copyright line. Version identity therefore rests on the React Native pin plus the matching headers, not on a version stamp in the Mach-O.

`licenses/allowed.json` lists `BSD-3-Clause`. This audit does not classify the SocketRocket LICENSE against that identifier.

## Uncertainty

- The shipped dylib has no DWARF. ZIP absence in the slice is shown by strings, CRC table, symbols, and the debug map. Live ZIP DWARF exists only in the rebuild archive object.
- The rebuild archive hashes belong to this local compile. A later rebuild can change object hashes even when the source hashes stay the same.
- `commands.log` no longer holds the iPhoneOS link line. iPhoneOS flags were read from `build.ninja`.
- SocketRocket 0.7.1 is not printed in the dependencies binary.
- Header copyright lines and the LICENSE copyright line are not the same text. Maintainers still need to choose which of LICENSE, PATENTS, and the header notices belong in a distribution package.
- This run did not inspect Catalyst, tvOS, or visionOS slices. The TestFlight staging path copies the local ios-arm64 Hermes slice.
- The rebuild tree is outside this worktree and may be absent for a later reviewer. The SDK-only checks still cover the shipped slices.

## What this run did not do

- No Hermes rebuild, no SDK change, and no large extract of the 664 MiB archive.
- No edit to `pending-reviews.json`, packaged notices, `licenses/allowed.json`, or CI.
- No signing, upload, release, pull request, or device run.
- No legal conclusion.

## Packaging follow-up

The sections above describe the package as it was inspected. The SocketRocket LICENSE, PATENTS and source header notice now ship in both Apple packages. `pending-reviews.json` now follows the merged license policy: `socketrocket-patents-v2` replaces `socketrocket-notice`, and ZIP/miniz no longer holds a review because the Unlicense is permitted and its notice ships. No approval is recorded.

### Mac Catalyst slices

Read from the same pinned SDK. The slice hashes match the files inside the pinned archives and a locally staged Catalyst app.

| Catalyst slice (`arm64` and `x86_64`) | SHA-256 |
| --- | --- |
| `React` | `473600cd8f32b971042ef7dacb47827747e92bfc56a8ce8307c2fc2d4522d38d` |
| `ReactNativeDependencies` | `d664627aab9d935dce2037a6e3f2777a51f6d95bf5a45f47b903c0b0335fc38c` |
| Stock `hermesvm` | `df657ea8e210d47c7cb089df38861bbc096ee25c7520787462524bd4279a2cf2` |

- The stock Catalyst `hermesvm` has none of the ZIP/miniz strings, CRC table, symbols or debug-map objects, in either architecture. `dtoa.c` remains as the control.
- It exports no Boost.Context symbol, unlike the stock ios-arm64 slice.
- `ReactNativeDependencies` contains `SRWebSocket`, so the SocketRocket review applies to Mac Catalyst too.
