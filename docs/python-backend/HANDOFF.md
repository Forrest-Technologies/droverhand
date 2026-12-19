# Backend implementation handoff

**In progress.** Start here after any interruption. The proposal in README records the original plan. Work since `14ee1026` is on `claude/peaceful-johnson-exn5gb` for a pull request into the implementation branch. Steven authorized implementation on `feature/python-backend-implementation` stacked on `feature/python-backend` (last verified base `c314cb745`, planning PR #1835). Preserve request and response contracts exactly, including errors, headers and stream ordering. Logic and performance fixes are allowed. Keep Microsoft Agent Framework. Brian owns all clients. Preserve authenticated SSE and replay per [wire.md](wire.md). No AG-UI adapter unless a concrete backend requirement arises.

## Restart in the dedicated implementation worktree

```sh
git status -sb
git fetch origin feature/python-backend feature/python-backend-implementation
git rev-parse HEAD origin/feature/python-backend origin/feature/python-backend-implementation
git log -8 --oneline
git log --oneline d73203189..HEAD -- backend
gh run list --branch feature/python-backend-implementation --limit 4
```

Check local changes and unpublished commits before editing. Preserve others' work. Read AGENTS.md, [engineering.md](engineering.md), [projects.csv](projects.csv), [surface.csv](surface.csv) and the latest CI logs. Use the FT workflow and independent Astra 6.3 review for important changes. **After every tested slice** update this checklist, stage only intended files, run `git diff --cached --check`, commit as Steven alone, push normally and compare `git rev-parse HEAD` with `git ls-remote origin refs/heads/feature/python-backend-implementation`. Never force push. If interrupted, inspect the commits above for changes since this checkpoint.

## Evidence and next actions

- [x] Python host and workers under backend/drover. Wire coverage reached 292 HTTP routes, 109 named request sets and 25 query sets. Exercise counts alone cannot establish parity.
- [x] Earlier full run started at `6522e43f5` passed 479 tests. Separate .NET comparison through `550474058` covered waiting pagination, secret replay, retry, grouped consent and send. See backend/tests/reference_server.py for intentionally corrected committed lastEventSeq.
- [x] `00a3fe00e` added member handback authorization, audit and notifications. `1c8b6cbb0` added held-button release and queued operator revalidation. 29 focused sandbox and connector tests passed with simulated controls.
- [x] Independent review found stale queued input through another bot sharing the screen. Reproduced before fixing. Both private and shared handback regression tests passed after resolving pending calls across the subtree. Ruff and mypy passed.
- [x] Independent static re-review cleared the shared-screen fix in `2e8ca4a87`. Its CI image job passed. The extended .NET differential suite passed in 25.73s on retry after an SDK workload initialization failure. It verifies takeover, handback with and without notes, completion, persisted answers and duplicate submissions. Python returns the committed cursor while .NET handback returns the preceding cursor.
- [x] Reference comparison landed in `bd6d4512b`. Watchdog marker checks and guest button operations now share a lock. Twelve Docker adapter tests and a local stub simulation of replacement, failed lift, retry and timer release passed. The simulation substituted guest utilities and did not exercise a real desktop.
- [x] Watchdog locking landed in `762c5ae18`. Per-space operator admission now reserves four separate release slots alongside four other inputs per API instance. Focused HTTP test passed for saturation, release capacity and cancellation recovery.
- [x] Full suite launched at `1c8b6cbb0` passed 481 tests in 376.50s with 292 wire rows. Later commits have separate focused evidence. Admission control landed in `d73203189`.
- [x] Reproduced stale queued operator input after pause and same-ID restart. Rechecked state and the handle secret row version under the sandbox gate. Both failing cases now pass, all eight sandbox PostgreSQL tests passed, Ruff and mypy passed.
- [x] `20615826` owns sandbox button holds per session, releases on role loss, and rechecks authority after a wake and on power controls. 68 sandbox and architecture tests passed. Simulated provider and stub guest tools only.
- [x] Full suite at `14ee1026` passed 483 tests with 2 keyring rehearsal skips on Linux with PostgreSQL 16. CI at that head failed only the license gate, resolved in `2b203bcd`.
- [x] `a89e479c` releases a person's held buttons inside a bot's own guest call, or refuses it with the .NET sentence, with no extra provider round trip. Verified with stub guest tools under real bash and flock. A paused row whose provider still runs answers unreachable, and a timed release still waits behind a person's own long command.
- [x] `54c0b378` checks every outbound address at connect time in providers/transport.py, writes bot grants as indirect and taints untrusted error results. `c113bcb1` ports TrustedProxies.cs, the routine-call, connector-output and push-test limits, admin checks on bot rules, sandbox options and tool grants, bounded limiter eviction and the sealed push key requirement. Full suite passed 789 tests with 2 keyring rehearsal skips. Rate limiters live in process memory per API process, as in .NET.
- [x] Left from those fixes, closed in the next batch. Sign-in limiter order and authorization before validation (`precedence.py`). A fresh install writes its push key. Saved refused host forms behave as .NET (tested, no change needed). `cutover/checks.py` reports bot-issued direct grants.
- [x] Run engine: deltas coalesce at 512 UTF-16 units or 100 ms (400 events to 4 or 5), 8 concurrent runs with a LISTEN wake (send-to-claim p50 285 to 10.8 ms, 3.5 to 31 runs/s), lease renewed every 15 s, loops survive errors, reason codes match RunService.cs. A spent tree budget also refuses the next model call, stricter than .NET on purpose (read folded into the existing meter read, 0.11 ms at 20 runs, 0.15 ms at 500, among 2M rows).
- [ ] Performance audit at `14ee1026`, shared machine, relative figures only. Each model delta commits its own transaction where RunEventWriter.cs batches to 512 characters or 100 ms. Each SSE wake reauthorizes and rereads per subscriber where RunEventFeed.cs serves from memory. The lease renews every second against 15 s. The pool is fixed at 10 with up to three listeners. The thread list needs an index on runs by space and thread. `b0bd5dbb` batches upload writes and skips unused parsers for office documents.
- [ ] Parity reconciliation at `14ee1026` found route, constant and policy names complete (292 shapes, 109 rules) and these behaviors absent. Port each with the .NET tests for it.
  - Done since: 8 concurrent runs, reason codes, cellular `end_call` and full cellular parity, sandbox network guard, `SandboxAdapters`, all 109 rules overridable, 18 audit actions, quota reserved before bytes are stored, empty 404, startup migration modes and setup code, per-table isolation suite and seeder gate (62 tables, 25 sys functions).
  - Initiative outreach rows, held delivery and the change check. Quiet routines stay archived. Bot mentions are stored and never run.
  - The worker claims one root run per process with a 0.5 s poll. .NET runs 8 with a LISTEN wake. Loops end on any error other than PostgreSQL or OS errors.
  - `tool.output`, `instructions.applied` and `memory_service_unavailable` are never emitted. Seven run status reason codes differ from RunService.cs and RunExecutor.cs.
  - Tool lookup (`tools_find`, `tools_use`, `tool_result_read`), result spill and request fitting. `web.search`. Cellular `end_call`. Pilot watcher. E2B adapter.
  - Sandbox network guard. Hosted preset cannot start because Policy.load never enables protected keys. `SandboxAdapters` is unread. 14 inactive rules reject any override.
  - 18 audit actions for schedules, rules, extensions, connectors and phone. Upload quota is checked after bytes are stored.
  - Unknown routes return a JSON 404 and 405 where .NET returns an empty 404. Startup migration modes and the setup code announcer differ.
  - No compose service or CI job runs the Python images. No worker service or shared socket volume. Environment names changed. The api image serves no client files.
  - Python has 412 test functions against about 4,600 .NET backend test methods. The per-table isolation suite and seeder gate have no counterpart.
- [x] Git credentials are delivered to sandbox commands and scrubbed from output (`git/command.py`). .NET never delivers sandbox environment secrets either. Redaction is linear (was quadratic) and the tool gate redacts arguments and results. Engine gate encoded-path bypass fixed. Images decode in a locked-down worker. Sandbox command locks match SandboxCommandLocks.cs (24 more database connections per process).
- [ ] Hosted preset still cannot start: port the certificate or key-service KeyRingProtection. Sandbox hold markers can be rewritten by a guest under the same uid; decision pending (server-side hold state recommended).
- [ ] Remaining session work: SSE served without a reread per wake; initiative, quiet routines and mentions; `tool.output`, `instructions.applied`, `memory_service_unavailable`; tool lookup, spill and request fitting; `web.search`; pilot watcher; E2B; packaging (compose services, worker and socket volume, env names, CI jobs, hadolint, image scan); handed-over work and the full instructions in live voice calls; `needs_sign_in` on refused refresh; index on runs by space and thread.
- [ ] Inspect sandbox power transitions on a real image.
- [ ] Rerun the full suite on the final commit. Test role loss and watchdog races on an isolated desktop image against SandboxPointerHolds.cs and SandboxControlService.cs. No physical desktop actions.
- [ ] Extend differential cases for untested errors, authorization, cancellation, consent and concurrent replay. Reconcile all rows in the inventories against implementation, background jobs, policy enforcement and packaging. Keep the .NET oracle until verified. Track any intentional logic changes with regression tests.
- [x] Live avatar transport: own receive-only WebRTC peer (aioice, pylibsrtp, pyOpenSSL) and OpenH264 2.6.0 built from a pinned commit by `build-openh264.sh`. Server parts of develop's avatar fixes (#1403 to #1668) and of issues #1637 (acknowledged frames, face connects while the model opens) and #1472 (stall recovery, voice fallback, the bot is told it has a face) are ported. Tests need `DROVER_OPENH264_LIBRARY`. The license gate runs with `--extra media`.
- [ ] Verify avatar media against real Simli and Talking Avatar sessions, real STUN/TURN and a phone, and the `openh264` Docker stage.
- [ ] Rehearse account and key transitions, data migration and rollback on disposable data only. Resolve license gate below. Verify all four runtime images and CI on final head.
- [ ] Repeat performance comparisons on idle, equivalent database connections. Earlier bot list and definition medians improved after `11b35c7ea`, tail latency was noisy. Record reproducible throughput, percentiles, memory and worker costs per engineering.md. Comment measured CPU candidates with the Rust rule. Depyler exception only, no installation or use.
- [ ] Obtain independent security and parity review, fix and rerun. Only after completion open the stacked implementation PR to feature/python-backend and tag Brian (@VelocityLabs). No merge, deployment or shared-beta migration.

## Decisions awaiting Steven

Check conversation for newer replies before acting. Pillow 13.0.0 MIT-CMU and the previously requested Python runtime exceptions are approved.

- [x] Steven approved cffi 2.1.1 MIT-0 and development-only certifi 2026.11.20 and pathspec 1.1.1 MPL-2.0 on 2026-12-18. Recorded in `2b203bcd`.
- [x] Steven chose reauthentication and re-pairing for legacy cookies and native and connector refresh on 2026-12-18. Announce it before cutover. Never silently invalidate existing access.
- [x] PyAV is not used: its wheels bundle GPL x264 and x265. Steven required live avatars and a permissive result; OpenH264 (BSD-2-Clause) replaced it. The gate now inspects compiled parts in every wheel. On 2026-12-19 Steven gave blanket approval for exactly named, permissive, non-reciprocal parts; the 12 runtime and 2 development parts are recorded and listed on PR #1837.
- [x] Steven on 2026-12-19: MPL stays excluded from anything that ships; certifi and pathspec keep their development-only exception, enforced by the serving-image check. Recorded on PR #1837.
- [ ] Sandbox hold state: Steven approved server-side state only if it adds no user-visible lag; otherwise keep the current hardening. Being measured.

## Reproduce checks

Use the managed DROVER_TEST_POSTGRES test connection on the Mac per AGENTS.md. Never print it. Verify the tunnel before testing. Use a fresh private output directory and disposable databases. From the worktree root run the following in zsh.

```sh
cd backend
umask 077
proof=$(mktemp -d)
uv lock --check
uv sync --locked
.venv/bin/ruff check
.venv/bin/ruff format --check
.venv/bin/mypy
uv export --locked --no-dev --extra media --format cyclonedx1.5 -o "$proof/runtime.cdx.json" >/dev/null
.venv/bin/python checks/licenses.py "$proof/runtime.cdx.json"
export DROVER_WIRE_REPORT="$proof/wire.json"
export DROVER_REHEARSAL_FRAMEWORK=/opt/homebrew/Cellar/dotnet/10.0.302/libexec/shared/Microsoft.AspNetCore.App/10.0.10
export DROVER_OPENH264_LIBRARY=/path/to/lib/libopenh264.so.8  # sh build-openh264.sh <prefix>
.venv/bin/python -m pytest -q -rs --tb=short
export DROVER_REFERENCE_DOTNET="$HOME/.dotnet/dotnet"
export DROVER_REFERENCE_SERVER="$PWD/../src/Drover.Server"
"$DROVER_REFERENCE_DOTNET" build "$DROVER_REFERENCE_SERVER" -c Release
.venv/bin/python -m pytest -q tests/reference_server.py --tb=short
```

Adjust machine-specific framework paths to installed ASP.NET Core 10 for keyring rehearsal and .NET 11 SDK for the trusted Release reference. Check skips explicitly. The reference comparison runs separately from discovery. Record the tested SHA, failures, skips and next action here. Keep local reports and credentials out of Git.
