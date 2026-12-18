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
- [ ] Left from those fixes. POST account/password and native/session count against the sign-in limit before authentication where .NET authenticates first. FastAPI rejects an invalid body with 400 before authentication and role checks where .NET answers 401, 403 or 404 first. A new Python install has no tool to create a sealed push key. Hosts in legacy numeric or trailing-dot form are now refused at save with no check of saved rows. Rows with `is_direct AND granted_by_bot_id IS NOT NULL` written by an earlier Python worker need review before cutover.
- [ ] Performance audit at `14ee1026`, shared machine, relative figures only. Each model delta commits its own transaction where RunEventWriter.cs batches to 512 characters or 100 ms. Each SSE wake reauthorizes and rereads per subscriber where RunEventFeed.cs serves from memory. The lease renews every second against 15 s. The pool is fixed at 10 with up to three listeners. The thread list needs an index on runs by space and thread. `b0bd5dbb` batches upload writes and skips unused parsers for office documents.
- [ ] Parity reconciliation at `14ee1026` found route, constant and policy names complete (292 shapes, 109 rules) and these behaviors absent. Port each with the .NET tests for it.
  - Initiative outreach rows, held delivery and the change check. Quiet routines stay archived. Bot mentions are stored and never run.
  - The worker claims one root run per process with a 0.5 s poll. .NET runs 8 with a LISTEN wake. Loops end on any error other than PostgreSQL or OS errors.
  - `tool.output`, `instructions.applied` and `memory_service_unavailable` are never emitted. Seven run status reason codes differ from RunService.cs and RunExecutor.cs.
  - Tool lookup (`tools_find`, `tools_use`, `tool_result_read`), result spill and request fitting. `web.search`. Cellular `end_call`. Pilot watcher. E2B adapter.
  - Sandbox network guard. Hosted preset cannot start because Policy.load never enables protected keys. `SandboxAdapters` is unread. 14 inactive rules reject any override.
  - 18 audit actions for schedules, rules, extensions, connectors and phone. Upload quota is checked after bytes are stored.
  - Unknown routes return a JSON 404 and 405 where .NET returns an empty 404. Startup migration modes and the setup code announcer differ.
  - No compose service or CI job runs the Python images. No worker service or shared socket volume. Environment names changed. The api image serves no client files.
  - Python has 412 test functions against about 4,600 .NET backend test methods. The per-table isolation suite and seeder gate have no counterpart.
- [ ] Git tokens and sandbox secrets are stored and never consumed. Port delivery together with CommandTranscript.Scrub.
- [ ] Inspect sandbox power transitions on a real image.
- [ ] Rerun the full suite on the final commit. Test role loss and watchdog races on an isolated desktop image against SandboxPointerHolds.cs and SandboxControlService.cs. No physical desktop actions.
- [ ] Extend differential cases for untested errors, authorization, cancellation, consent and concurrent replay. Reconcile all rows in the inventories against implementation, background jobs, policy enforcement and packaging. Keep the .NET oracle until verified. Track any intentional logic changes with regression tests.
- [ ] Finish live avatar transport in drover/voice. Signaling and selection use fake peers in tests. VoiceProviders.avatar_peer defaults to None and returns avatar_unavailable. Verify ICE address restrictions, revocation and real media after dependency decision.
- [ ] Rehearse account and key transitions, data migration and rollback on disposable data only. Resolve license gate below. Verify all four runtime images and CI on final head.
- [ ] Repeat performance comparisons on idle, equivalent database connections. Earlier bot list and definition medians improved after `11b35c7ea`, tail latency was noisy. Record reproducible throughput, percentiles, memory and worker costs per engineering.md. Comment measured CPU candidates with the Rust rule. Depyler exception only, no installation or use.
- [ ] Obtain independent security and parity review, fix and rerun. Only after completion open the stacked implementation PR to feature/python-backend and tag Brian (@VelocityLabs). No merge, deployment or shared-beta migration.

## Decisions awaiting Steven

Check conversation for newer replies before acting. Pillow 13.0.0 MIT-CMU and the previously requested Python runtime exceptions are approved.

- [x] Steven approved cffi 2.1.1 MIT-0 and development-only certifi 2026.11.20 and pathspec 1.1.1 MPL-2.0 on 2026-12-18. Recorded in `2b203bcd`.
- [x] Steven chose reauthentication and re-pairing for legacy cookies and native and connector refresh on 2026-12-18. Announce it before cutover. Never silently invalidate existing access.
- [ ] PyAV 19.1.0 wheels bundle GPL x264 and x265 as well as LGPL FFmpeg and other LGPL libraries, verified by inspecting the x86_64, aarch64 and macOS arm64 wheels. Not approved. Await Steven's choice between deferring live avatars and building PyAV against a decoder-only FFmpeg. checks/licenses.py reads wheel metadata only and would pass it as BSD-3-Clause.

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
uv export --locked --no-dev --format cyclonedx1.5 -o "$proof/runtime.cdx.json" >/dev/null
.venv/bin/python checks/licenses.py "$proof/runtime.cdx.json"
export DROVER_WIRE_REPORT="$proof/wire.json"
export DROVER_REHEARSAL_FRAMEWORK=/opt/homebrew/Cellar/dotnet/10.0.302/libexec/shared/Microsoft.AspNetCore.App/10.0.10
.venv/bin/python -m pytest -q -rs --tb=short
export DROVER_REFERENCE_DOTNET="$HOME/.dotnet/dotnet"
export DROVER_REFERENCE_SERVER="$PWD/../src/Drover.Server"
"$DROVER_REFERENCE_DOTNET" build "$DROVER_REFERENCE_SERVER" -c Release
.venv/bin/python -m pytest -q tests/reference_server.py --tb=short
```

Adjust machine-specific framework paths to installed ASP.NET Core 10 for keyring rehearsal and .NET 11 SDK for the trusted Release reference. Check skips explicitly. The reference comparison runs separately from discovery. Record the tested SHA, failures, skips and next action here. Keep local reports and credentials out of Git.
