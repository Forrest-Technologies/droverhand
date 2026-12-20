# Apple Hermes ZIP/miniz and SocketRocket audit

This directory records whether ZIP/miniz code ships in the local iOS Hermes slice, and which SocketRocket notice belongs to the pinned React Native 0.88.2 Apple dependencies, for [#1836](https://github.com/Forrest-Technologies/droverhand/issues/1836). It grants no license approval, no allowlist change, and no permission to distribute.

The unsigned iOS staging app copies `sdk/local/hermesvm.xcframework` ios-arm64 and `ReactNativeDependencies.xcframework` ios-arm64. The Mac Catalyst candidate copies the stock Catalyst slices. Those binaries stay outside the repository.

## What to read

| File | Purpose |
| --- | --- |
| [RESULTS.md](RESULTS.md) | Shipping evidence, provenance, and uncertainty |
| [REMAINING-DECISIONS.md](REMAINING-DECISIONS.md) | Decisions that this audit leaves open |
| [pins.json](pins.json) | SHA-256 values for the inspected artifacts and upstream files |
| [evidence/socketrocket-0.7.1-LICENSE.txt](evidence/socketrocket-0.7.1-LICENSE.txt) | Exact SocketRocket 0.7.1 LICENSE text |
| [evidence/socketrocket-0.7.1-PATENTS.txt](evidence/socketrocket-0.7.1-PATENTS.txt) | Exact SocketRocket 0.7.1 PATENTS text |
| [check.py](check.py) | Reproducible checks against the pinned SDK |

## How to re-run the checks

```sh
export DROVER_APPLE_SDK=/path/to/pinned/apple-sdk
export DROVER_APPLE_STAGED_APP=/path/to/DroverHand.app
client/apple/audit/run.sh
```

`DROVER_APPLE_STAGED_APP` is optional. When the SDK sits beside the local Hermes rebuild tree, the check also inspects `libhermesvm_a.a` and `zip.c.o`. Set `DROVER_APPLE_REBUILD_ROOT` to that tree if it is not the SDK parent.

The check reads the SDK in place. It does not rebuild Hermes or edit notices. It also confirms the framework hashes that distribution preflight expects, and that the packaged SocketRocket texts match the recorded evidence. A passing run confirms the recorded hashes and the ZIP/miniz and SocketRocket observations in [RESULTS.md](RESULTS.md). Distribution preflight still fails closed.
