# Isolated Android Hermes ZIP/miniz inspection

This directory records whether ZIP/miniz code ships in the stock Android Hermes libraries for [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836). It also records what a no-Boost.Context Android rebuild would require, using the Apple host's prior rebuild as the comparison. It does not rebuild Hermes, change Gradle, edit the release audit, grant a license approval, or run a device.

The shipped host still resolves `com.facebook.hermes:hermes-android:260318099.0.5`. Release uses the `-release` AAR. Debug uses the `-debug` AAR.

## What to run

```sh
client/android/experiments/hermes/run.sh
```

The script uses a cached AAR when the Gradle hash matches [pins.json](pins.json). Otherwise it fetches the Maven Central artifact. It then:

1. Checks the tagged Hermes source files that decide ZIP linkage and Boost.Context.
2. Extracts one ABI at a time from each AAR, so scratch stays well under 1 GB.
3. Maps each stripped JNI `libhermesvm.so` to the unstripped prefab copy by GNU build-id and by `.text` / `.rodata` / `.data`.
4. Streams DWARF from the unstripped copy and checks whether `zip.c` still describes live code or data.

Scratch output stays out of the repository. Set `HERMES_EXPERIMENT_KEEP_SCRATCH=1` to keep the temporary directory.

This is not a Hermes rebuild, a link-map from a local compile, or a device run. The Android NDK `llvm-dwarfdump`, `llvm-readelf`, and `llvm-nm` tools are required.

## Findings from the 2026-12-18 run

See [evidence/RESULTS.md](evidence/RESULTS.md). ZIP/miniz source paths remain in the unstripped debug info. The matching stripped libraries do not contain the ZIP/miniz code or data. Boost.Context still ships on every inspected ABI.
