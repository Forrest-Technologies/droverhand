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
| collect-search | collect | 2 | 5 (3 / 2 / 0) | 1 / 3 / 0 | 0 | 1685.0 |
| visual-target (one visual-only target) | ordinary | 1 | 2 (1 / 1 / 0) | 1 / 0 / 0 | 1027 | 1295.501 |
| visual-target | vision | 1 | 3 (2 / 1 / 0) | 1 / 2 / 0 | 2054 | 1591.003 |
| sustained-hold (750 ms) | ordinary | 1 | 2 (1 / 1 / 0) | 1 / 0 / 0 | 0 | 1255.0 |
| sustained-hold | queued | 1 | 1 (0 / 1 / 0) | 1 / 0 / 0 | 0 | 1240.0 |

What these counts show honestly:

- Queued exact batches reduce device jobs for ten form entries from 20 to 1 and for six navigation presses from 12 to 1, with zero decision calls and one planner turn to author the plan. A single-step exact hold still uses one single-action job (no batch job) in the current pilot, with one look and planner turn eliminated compared with the ordinary baseline.
- Collection uses the same five device jobs as the ordinary three-screen pass, but replaces three planner turns with three decision calls plus one plan-authoring planner turn (four recorded model calls versus three). Its modeled time is lower only because the synthetic `decision_ms` assumption is lower than `planner_ms`; the fixture does not prove that on hardware.
- The scripted vision target is slower and sends more model calls and bytes than the ordinary baseline: the adaptive sight step uses two picture looks (decision and completion read) and two decision calls against one planner turn. The harness reports this limitation rather than hiding it.
- These offline counts do not establish #1670's 50% latency reduction on hardware and make no live speed claim for #1813.

## Partial failure safety (offline scripted device)

Each safety case drives the real `PilotRunner` with a multi-step exact routine batch and injects one scripted device fault. `safe` requires the expected stop reason and step, the executed prefix matching exactly the actions before the fault, no repeated action, and consistent `actions`/`stepsDone` accounting. On disconnect only the fixture knows what ran. The caller’s counts and next step remain unknown.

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

## Live measurements collected here

None. No live measurements file was supplied or produced in this environment, so there is no live median/p95, live call/job count, live cost, or hardware latency claim here. The analyzer has been tested only against synthetic test records in `tests/test_computer_benchmark.py`.

## Verification performed and not performed

Performed offline:

- `python -m ruff check`, `python -m ruff format --check` on the harness and test file: clean.
- `python -m pytest -q tests/test_computer_benchmark.py`: 15 passed.
- `python -m mypy` reports no errors in the new harness or test file; the full Windows run still reports unrelated pre-existing platform errors in `drover` (`os`/`asyncio` Unix attributes) and other files.
- Offline CLI run captured in the table above.

Not run or not checked:

- Real Android, desktop, or Chromium device runs; Android build/emulator; signed package upgrade.
- Real model/decision provider calls, live latency, live cost, and vision accuracy; watcher behavior under live timing.
- Real connector transport, PostgreSQL/RLS engine suite, and device-side queue interruption; the one pre-existing Windows `test_pilot.py` picture test failed on a platform `select` error unrelated to this harness.
- Browser/client checks and unrelated backend suites were not run for this verification fixture.
