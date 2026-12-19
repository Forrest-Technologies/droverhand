# Android Hermes ZIP/miniz inspection results

Evidence date: 2026-12-18. Command: `client/android/experiments/hermes/run.sh`. This record grants no license approval, no Hermes rebuild, and no release clearance.

## Conclusion

ZIP/miniz **code and data do not ship** in the stock Android `libhermesvm.so` images for `hermes-android` 260318099.0.5. That holds for the stripped JNI libraries and for the matching unstripped prefab libraries, on `arm64-v8a`, `armeabi-v7a`, `x86`, and `x86_64`, in both the release AAR and the debug AAR.

The earlier uncertainty came from debug paths. Unstripped copies still contain `external/zip/src/zip.c` and a DWARF compile unit for that file. Those records are type and file-name leftovers. They have no `DW_AT_low_pc`, no ranges, no locations, and no named live subprograms. The loadable image has none of the `zip.c` error strings and none of the miniz compact CRC-32 table.

Boost.Context **does ship** on every inspected ABI. Each stripped library still exports `hoost_make_fcontext`, `hoost_jump_fcontext`, and `hoost_ontop_fcontext`. Unstripped DWARF still names `external/boost/boost_1_86_0` and places `hoost_make_fcontext` at a live address.

This inspection does not approve Unlicense, BSL-1.0, or any other pending term. It also does not update the release audit. A later Hermes AAR needs the same check again.

## Pinned artifacts

| Artifact | SHA-256 |
| --- | --- |
| `hermes-android-260318099.0.5-release.aar` | `1c171d2ace4057127a91ee543c3fd17206fce5053c2ea85aa9376473f1e200eb` |
| `hermes-android-260318099.0.5-debug.aar` | `4dcdb4a0c518e4866ac40afc7c067d5efa3727782e6ca3da8284ff70466bd02c` |
| Hermes tag `hermes-v260318099.0.5` commit | `9a115f15785851f4ff2747ebb090ddd066fc8ad2` |

Maven Central published SHA-256 files match those AAR hashes. React Native 0.88.2 pins the same Hermes tag in `packages/react-native/sdks/.hermesv1version`.

Release JNI `arm64-v8a/libhermesvm.so` SHA-256 `692e6644a32faead01e1a06b8b95d49b1c77c0b7e687e8cf09c26f46ff8bf55d` matches the existing Android audit pin. The other ABI hashes are in [pins.json](../pins.json).

## Build-id mapping

Each stripped JNI library and its unstripped prefab copy share one GNU build-id. Their `.text`, `.rodata`, and `.data` address, offset, and size also match. Strip removed `.debug_*` and `.symtab`. It did not rewrite the loadable image. DWARF from the unstripped copy therefore describes the same code and data that ship in the stripped library.

| Flavor | ABI | Build ID | Stripped bytes | Unstripped bytes |
| --- | --- | --- | --- | --- |
| release | arm64-v8a | `9656335ff0a3364f53a068ef9b52be3d68924068` | 2705536 | 67279688 |
| release | armeabi-v7a | `c6ab1ea0b5173eee84473003e3b1f65334b1744e` | 1883936 | 60042784 |
| release | x86 | `8b05b5375c81c3bf7cb03edc449752bd70c75d4d` | 3270440 | 61371608 |
| release | x86_64 | `dfce53c7b4868a1e94920e7b2e494edb8ff6dc4a` | 2832176 | 65247016 |
| debug | arm64-v8a | `06e775392b75e8ff8b738854d22a2a388f805a17` | 4021008 | 96766976 |
| debug | armeabi-v7a | `9f6d51229ea21cb07708dc5970f72807186defbb` | 2959064 | 85860688 |
| debug | x86 | `8f4642276ed36cf821298466de96053d8dd2f01e` | 5207404 | 88106844 |
| debug | x86_64 | `c3a622e07ed3346e70cc85e992b6a9edd1cc4078` | 4346392 | 93578304 |

The unstripped compile directories are GitHub Actions paths under `/__w/hermes/hermes/android/.cxx/`. Release used `MinSizeRel`. Debug used `Release` with the debugger enabled, matching `android/build.gradle.kts`. The producer is Android clang 18.0.2 from NDK 27.1.12297006, with LTO.

A control compile unit for `external/dtoa/dtoa.c` still has `DW_AT_low_pc` and named subprograms on every ABI. DWARF streaming itself is working. ZIP is the unit that lost its live addresses.

## Upstream link evidence

Tagged files, hashes in [pins.json](../pins.json):

- [`external/CMakeLists.txt`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/CMakeLists.txt) always adds `external/zip`.
- [`external/zip/CMakeLists.txt`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/zip/CMakeLists.txt) builds `zip` from `src/zip.c`. miniz is included from `src/miniz.h`.
- [`lib/CompilerDriver/CMakeLists.txt`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/lib/CompilerDriver/CMakeLists.txt) links `zip` into `hermesCompilerDriver`. [`CompilerDriver.cpp`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/lib/CompilerDriver/CompilerDriver.cpp) is the VM-tree caller of `zip_open`. That file is the compiler driver used by `hermesc`, not a runtime VM source.
- [`lib/CMakeLists.txt`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/lib/CMakeLists.txt) still puts `zip_obj` into `hermesvm_a` and `hermesvmlean_a`, then links `hermesvm` with `--whole-archive`. That is why ZIP debug info can enter `libhermesvm.so` even though `CompilerDriver.cpp` is absent from every inspected DWARF dump.
- LTO plus unused-code elimination then dropped the ZIP code and data. The compile unit remained as abstract debug info.
- ZIP terms on this tag are the [`UNLICENSE`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/zip/UNLICENSE) and the Unlicense footer of [`miniz.h`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/zip/src/miniz.h). `zip.c` still begins mid-disclaimer.

No local link map was produced. The build-id match plus dead ZIP DWARF is the substitute that stayed inside the disk budget.

## What a no-Boost.Context Android build would require

The Apple host already depends on this split. [`client/apple/README.md`](../../../../apple/README.md) requires `local/hermesvm.xcframework` built without Boost.Context for iOS. Catalyst uses the stock Hermes slice. Upstream [`utils/build-apple-framework.sh`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/utils/build-apple-framework.sh) passes `-DHERMES_ALLOW_BOOST_CONTEXT=0` for Catalyst only. Stock iOS frameworks keep the default. The Apple rebuild is a separate local xcframework. It does not cover the Android AAR.

On this Hermes tag, [`CMakeLists.txt`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/CMakeLists.txt) defaults `HERMES_ALLOW_BOOST_CONTEXT` to `1` (auto). Auto enables Boost.Context unless AddressSanitizer or Emscripten is on. Setting the flag to `0`:

1. Sets `HERMES_USE_BOOST_CONTEXT=0`.
2. Leaves `BOOST_CONTEXT_LIB` empty.
3. Skips [`external/boost`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/external/CMakeLists.txt).
4. Compiles [`lib/Support/StackExecutor.cpp`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/lib/Support/StackExecutor.cpp) on the fallback path, which runs the callback on a `SerialExecutor` worker thread instead of a Boost fiber with a protected stack.

Stock [`android/build.gradle.kts`](https://github.com/facebook/hermes/blob/hermes-v260318099.0.5/android/build.gradle.kts) never passes `HERMES_ALLOW_BOOST_CONTEXT`. That matches the `hoost_*` exports in the published AAR.

An Android rebuild that copied the Apple iOS choice would need all of the following, none of which this experiment did:

- Hermes source at `hermes-v260318099.0.5`, or an equivalent pinned tree.
- A host `hermesc` build, because the Android Gradle file imports host compilers.
- NDK 27.1.12297006, CMake, and a four-ABI `hermesvm` build with the same Intl, LTO, and Release/MinSizeRel split the stock AAR used.
- `-DHERMES_ALLOW_BOOST_CONTEXT=0` on every Android ABI.
- A new AAR with new hashes, then a new native inspection. `hoost_*` must be gone. LLVH, Dragonbox, Lucent dtoa, and the other pending native terms would still need their own review.
- Runtime checks for the `SerialExecutor` fallback. Disabling Boost.Context changes stack switching. It is not a drop-in binary edit of the stock `.so`.
- A separate look at ReactAndroid Boost 1.83.0 headers. Those are not removed by a Hermes Boost.Context flag.

This experiment did not rebuild Hermes. A four-ABI LTO Android build needs the source tree, host compiler, NDK objects, and unstripped libraries. That exceeds the 1 GB extra-disk budget. The inspection itself extracted one unstripped library at a time and deleted scratch afterwards. Peak extra space stayed under that budget.

`hermes-android` 260318099.0.9 was not inspected.

## What this run did not do

- No Hermes rebuild, no link map from a local compile, and no Gradle or audit edit.
- No device, emulator, signing, or APK install.
- No inspection of the Apple `local/hermesvm.xcframework`. That SDK tree was not present in this workspace. Apple evidence is the host README, `sdk.sh`, and the tagged Apple framework script.
- No license approval and no change to `licenses/allowed.json`.
