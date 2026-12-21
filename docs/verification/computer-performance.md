# Computer performance verification fixture

This document contains **offline scripted fixture results** and the protocol for ingesting live device and model measurements. It does not claim live device performance. No real Android, desktop, or Chromium device, model provider, PostgreSQL instance, or network call was used for these results. The relevant Wave 37 issues remain open; #1670 still needs live 50% latency evidence and #1813 still needs live routine and vision benchmarks.

## Files

- [computer_benchmark.py](../../backend/checks/computer_benchmark.py) is the reproducible offline suite, live measurement validator, and paired analysis CLI.
- [test_computer_benchmark.py](../../backend/tests/test_computer_benchmark.py) covers the offline suite, partial failure safety, live protocol validation, analysis claims, and CLI behavior.
- This document records the offline numbers and the live evidence protocol.

## Reproduce

From `backend/` (run from that working directory so `drover` and `checks` resolve):

```bash
.venv/Scripts/python -m checks.computer_benchmark offline
.venv/Scripts/python -m checks.computer_benchmark offline --json --output computer-benchmark-offline.json
.venv/Scripts/python -m checks.computer_benchmark analyze path/to/live-measurements.jsonl --min-pairs 30
.venv/Scripts/python -m checks.computer_benchmark analyze path/to/live-measurements.jsonl --min-pairs 30 --json
```

On Linux the equivalent is `uv run python -m checks.computer_benchmark offline` (adjust the interpreter path).

Run the focused tests with:

```bash
.venv/Scripts/python -m pytest -q tests/test_computer_benchmark.py
```

## Methodology

The offline suite drives the actual Python `PilotRunner` and `PilotPlan.read` from `drover.connectors.pilot` with a deterministic scripted device (`ScriptedDevice`), an always-allowing scripted authority, and scripted decision responses. Sight and collection flows use the real `_SystemOneDecider`; queued exact flows assert zero decision calls. The scripted device records every device job (look, single action, batch) and every executed action, and returns `PilotScreen`/`PilotActionResult` values like a connector transport. No connector socket, database, model provider, or real device is contacted.

The ordinary baseline uses the same scripted device and operation timing but models ordinary computer control: one look job, one planner turn, and one single-action job per action (collection reads and judges each screen and scrolls between screens with a single action job). A pilot flow counts one planner turn for authoring the plan call; queued exact batches add no decision calls. Watcher calls are zero in these offline flows; the live protocol includes `watcherCalls`.

Counts (`jobs`, `lookJobs`, `actionJobs`, `batchJobs`, `plannerCalls`, `decisionCalls`, `watcherCalls`, `bytes`, `actions`) are deterministic for the fixture. `modeledMs` is separate arithmetic from the default synthetic `FixtureTiming` assumptions (ms): look claim 15, action claim 15, capture 40 per picture, upload 0.5 per KiB, execution 25 per action, planner 1200, decision 120, watcher 1200. **Those timings are assumptions, not measurements.** The suite is reproducible because it does not report wall-clock time.

## Offline scripted results (this environment)

Run on 20 December 2026 with Python 3.13.17 on Windows, offline, against the actual Python pilot in this checkout. These are fixture numbers only.

| Workload | Flow | Actions | Device jobs (look / action / batch) | Planner / decision / watcher calls | Bytes | Modeled ms (synthetic) |
| --- | --- | ---: | --- | --- | ---: | ---: |
| form-draft (ten fields, no submit) | ordinary | 10 | 20 (10 / 10 / 0) | 10 / 0 / 0 | 0 | 12550.0 |
| form-draft | queued | 10 | 1 (0 / 0 / 1) | 1 / 0 / 0 | 0 | 1465.0 |
| navigation (six repeated presses) | ordinary | 6 | 12 (6 / 6 / 0) | 6 / 0 / 0 | 0 | 7530.0 |
| navigation | queued | 6 | 1 (0 / 0 / 1) | 1 / 0 / 0 | 0 | 1365.0 |
| collect-search (three screens) | ordinary | 2 | 5 (3 / 2 / 0) | 3 / 0 / 0 | 0 | 3725.0 |
| collect-search | collect | 2 | 3 (1 / 2 / 0) | 1 / 3 / 0 | 0 | 1655.0 |
| visual-target (one visual-only target) | ordinary | 1 | 2 (1 / 1 / 0) | 1 / 0 / 0 | 1027 | 1295.501 |
| visual-target | vision | 1 | 2 (1 / 1 / 0) | 1 / 2 / 0 | 1027 | 1535.501 |
| sustained-hold (750 ms) | ordinary | 1 | 2 (1 / 1 / 0) | 1 / 0 / 0 | 0 | 1255.0 |
| sustained-hold | queued | 1 | 1 (0 / 1 / 0) | 1 / 0 / 0 | 0 | 1240.0 |

What these counts show honestly:

- Queued exact batches reduce device jobs for ten form entries from 20 to 1 and for six navigation presses from 12 to 1, with zero decision calls and one planner turn to author the plan. A single-step exact hold still uses one single-action job (no batch job) in the current pilot, with one look and planner turn eliminated compared with the ordinary baseline.
- Collection reuses the screen returned by each scroll. It takes three jobs instead of five, with one planner call and three decision calls.
- Vision reuses the returned state and transfers the same picture bytes as ordinary use. Two additional decision calls still make it slower under these synthetic assumptions.
- These offline counts do not establish #1670's 50% latency reduction on hardware and make no live speed claim for #1813.

## Partial failure safety (offline scripted device)

Each safety case drives the real `PilotRunner` with a multi-step exact routine batch and injects one scripted device fault. `safe` requires the expected stop reason and step, the executed prefix matching exactly the actions before the fault, no repeated action, and consistent `actions`/`stepsDone` accounting. On disconnect only the fixture knows what ran. The caller's counts and next step remain unknown.

| Scenario | Fault | Reason | Step | Steps done | Actions executed | Repeated | Safe |
| --- | --- | --- | --- | ---: | --- | ---: | --- |
| refusal-at-step-3 | refused after 2 | `stuck` | `s3` | 2 | `Step 1`, `Step 2` | 0 | true |
| pause-at-step-2 | paused after 1 | `person_took_over` | `s2` | 1 | `Step 1` | 0 | true |
| ambiguous-after-action | ambiguous after 1 | `needs_person` | `s2` | 1 | `Step 1` | 0 | true |
| timeout-before-action | timeout after 0 | `stuck` | `s1` | 0 | none | 0 | true |
| disconnect-after-acting | raised after 1 | `device_gone` (harness maps the transport `OSError`) | unknown | unknown | `Step 1` | 0 | true |

This proves the Python pilot's accounting and no-repeat behavior against a scripted device. It does not prove Android or desktop driver behavior, real connector transport timing, or device-side queue interruption; those require live device tests.

## Live measurement protocol

Live records are JSON Lines, one object per trial with `protocol` set to `wave37-computer-benchmark/1` and `provenance` set to `live`. The analyzer rejects `offline-scripted` or any other provenance. Required fields:

| Field | Type and unit | Meaning |
| --- | --- | --- |
| `protocol` | string | Exactly `wave37-computer-benchmark/1` |
| `provenance` | string | Exactly `live` |
| `target` | non-empty string | Target class, such as `android`, `desktop`, `chromium` |
| `device` | non-empty string | Device and OS/version |
| `revision` | non-empty string | App/package/server revision |
| `model` | non-empty string | Planner model |
| `decisionModel` | optional string or null | Decision model when used; ignored for pairing keys |
| `workload` | non-empty string | Task identifier matching paired runs |
| `flow` | string | `ordinary`, `queued`, `vision`, or `collect` |
| `pair` | non-empty string | Paired trial identifier, unique within the comparison key |
| `trial` | integer, at least 1 | Trial number; both records of a pair must match |
| `warmup` | boolean | Warmups are validated and excluded from statistics |
| `success` | boolean | Task outcome; failures stay in the statistics |
| `wrongActions` | integer, at least 0 | Wrong-action count |
| `endToEndMs` | number, at least 0 | End-to-end task time |
| `perSuccessfulActionMs` | number >= 0 or null | Time per successful action |
| `plannerCalls` | integer, at least 0 | Planner model calls |
| `decisionCalls` | integer, at least 0 | Decision model calls |
| `watcherCalls` | integer, at least 0 | Watcher model calls |
| `jobs` | integer, at least 0 | Connector jobs |
| `bytes` | integer, at least 0 | Uploaded/downloaded bytes |
| `captureMs` | number, at least 0 | Capture time |
| `uploadMs` | number, at least 0 | Upload time |
| `claimWaitMs` | number, at least 0 | Claim wait |
| `inferenceMs` | number, at least 0 | Inference time |
| `executionMs` | number, at least 0 | Execution time |
| `stopToLastInputMs` | number >= 0 or null | Stop-to-last-input latency when a stop was exercised |
| `cost` | number, at least 0 | Recorded cost |
| `currency` | non-empty string | Currency; a comparison group must use one currency |

Optional `notes` is a string. Unknown fields and wrong types are rejected with the line number and field name. Records are paired by `(target, device, revision, model, workload, pair)`, and each pair needs exactly one `ordinary` record and one candidate-flow record with matching `trial` and `warmup`. Comparisons are grouped per workload and candidate flow; mixed targets, devices, revisions, models, or currencies are not compared across groups.

Analysis computes per flow: trial and failure counts, success rate, total wrong actions, median and nearest-rank p95 end-to-end time, median successful end-to-end time, median metrics for per-successful-action time, calls, jobs, bytes, capture/upload/claim/inference/execution/stop-to-last-input, and median/total cost. Failed trials remain in the overall median/p95 and are reported separately. The speed comparison uses only pairs where both runs succeeded without wrong actions. A claim requires at least `--min-pairs` such pairs after warmup (default 30), no drop in overall success rate, zero candidate wrong actions across measured trials and positive medians. The comparison uses unrounded medians for the 50% threshold. The displayed percentage is rounded. Otherwise the report says `No speed claim` or `Does not meet` and states why.

## What the integration checks establish

The offline figures above count work. No paired hardware trials with real decision and planner providers have been recorded. There is no measured latency, cost, accuracy or speedup claim.

The integration branch was exercised on 20 December 2026.

- The browser pilot used an actual PostgreSQL tenant, a browser-only grant and a paired connector. The broker queued a click, the test peer claimed it and returned its result, and the pilot accepted that result. A different tab and a revoked grant were refused. This check uses a simulated peer.
- A separate Chromium smoke test exercised the extension on a local test page. The connector client also paired with the Python API over loopback.
- On Linux ARM64, the driver store fetched and verified the pinned 0.73.1 package. An isolated Xvfb display measured 936 by 688 pixels. The driver listed and captured a disposable 320 by 180 Tk window. With no window manager it refused foreground delivery because focus was unconfirmed. Under Fluxbox, clicking the fixture button at (150, 80) changed the window title as expected. This exercised the driver directly, separate from CLI consent.
- The synthetic failure cases cover partial refusal, ambiguous delivery, timeout and disconnection. The caller stops after a partial result and never assumes the unacknowledged suffix ran. Only an explicit unsupported-job response on an older screen peer permits single-job fallback.

Remaining checks include signed Android build and upgrade, local pause during a live queue, native Windows and macOS sessions, the whole browser and desktop path from a planner through the worker, and paired timing trials on each target. Keep unsuccessful trials and wrong actions in the record.
