# Apple Hermes ZIP/miniz and SocketRocket audit

This audit checks the pinned upstream iOS and Mac Catalyst binaries for ZIP/miniz and verifies the SocketRocket evidence for React Native 0.88.2.

The candidates use the stock slices in the upstream Hermes archive. The local rebuild is historical evidence only.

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

Set `DROVER_APPLE_STAGED_APP` to check the unsigned iOS app. The optional `DROVER_APPLE_REBUILD_ROOT` is only for reproducing the historical comparison.

The check reads the SDK in place. It does not rebuild Hermes or edit notices. It also confirms the framework hashes that distribution preflight expects, and that the packaged SocketRocket texts match the recorded evidence. A passing run confirms the recorded hashes and the ZIP/miniz and SocketRocket observations in [RESULTS.md](RESULTS.md). Distribution preflight still fails closed.
