# Proposed Python engineering standard

Apply to new backend code at kickoff. These are proposed review and CI requirements. No dependencies have been adopted yet.

## Code and delivery

- Select a supported CPython minor with wheels for every deployment target after verifying MAF, platform and dependency compatibility. Pin interpreter, build images, actions and full transitive graph. Use pyproject.toml, uv lock and frozen installs. Check exact package and bundled native licenses against AGENTS before adoption, vulnerability advisories, provenance, secret scanning and SBOM. Review upstream framework releases and measure regressions before upgrades.
- Require Ruff format and lint (including imports, async, security, exception and modernization checks), strict mypy, pytest with strict markers and warnings as errors, plus import boundary tests. No untyped public functions, unchecked Any across boundaries, blanket suppressions or silent exception handlers. Document narrow exceptions with reason, owner and removal test. Keep tests deterministic. Use real disposable PostgreSQL, recorded provider fixtures and separate opt-in live suites.
- Use snake_case functions and modules, PascalCase types, explicit imports, immutable value objects, typed IDs, aware UTC timestamps and Decimal for money. Keep wire aliases explicit. Match accepted legacy inputs deliberately, including omission versus null. Map errors centrally to existing status and problem details. Keep domain logic independent of ASGI, persistence and vendor types. One concrete repository per aggregate. Services own transactions. Use protocols only at genuine interchangeable boundaries.
- Use structured concurrency with bounded queues and pools. Propagate cancellation, release resources in finally blocks, set deadlines and stream with backpressure. Move blocking calls off the event loop with bounded capacity. Separate CPU workers where measurements justify them. Retry only safe operations with bounded jitter and deadlines. Persist lease and idempotency evidence before external effects. Reconcile ambiguous outcomes before retrying. Never rely on process memory for job ownership, rate limits across replicas or approval state.

## Security and continuity gates

1. Preserve PostgreSQL RLS, composite space foreign keys, user ownership, GlobalTables.manifest and tests/Drover.Data.Tests/SystemFunctions.manifest. Validate non-owner runtime roles with no BYPASSRLS. Fail closed on missing scope. Set drover.space_id and drover.user_id transaction-locally from verified context as the first statement, as in TenantTransactionInterceptor. Bind parameters. Never carry a transaction across external I/O. Reauthorize after waits. Test all tables and sys functions, cross-space and cross-user denial, rollback, cancellation, pooled connection reuse and concurrent jobs.
2. Preserve cookie, native, connector and callback scheme separation, antiforgery, stamp and membership checks, recovery, throttles, proxy trust, body limits, stream guards and audit. Test current password hashes, security stamps, device trust, refresh rotation semantics, reset links and outstanding sign-ins. Require proof of compatibility or an explicitly approved transition. Do not silently sign everyone out.
3. Inventory DataProtectionSecretVault, KnownBrowser, PushKeyStore, EgressTokens, memory endpoints and framework-generated protected state. Rehearse a one-time offline conversion with supported platform APIs and generated keys only. Bind vault values to purpose, space and secret ID and preserve audience checks. Use managed key custody and maintained authenticated encryption. No plaintext staging, telemetry, prompts or exports. Check row counts, decryption, wrong-context rejection, interruption, key rotation and reverse conversion on a clone. Remove conversion tooling from the target runtime. Preserve old keys and encrypted backups under existing controls until rollback is retired.
4. Derive tool lists from effective grants, enforce again at execution and after approval, and narrow deployment, space and bot limits. Pin the runtime per run. Verify descendant and audience boundaries, revocation during streams, stale decisions and tool replay. Treat provider, MCP, extension, file and client content as untrusted. Preserve network destination policy through resolution and redirects, sandbox separation, path containment, output limits, redaction and consent. Deny by default on policy or identity failure.
5. Store canonical messages separately from opaque versioned checkpoints. Never load executable serialized state. Drain old active work or recover from durable messages and the effect ledger. Quarantine unresolved calls. Rehearse fresh database creation and every supported upgrade from the existing EF history before retiring EF. Compare schema, indexes, partitions, grants, policies, functions and triggers. Baseline future Python migrations only after equivalence is proven.

## Performance budget and Rust rule

Measure both versions on identical hardware, database snapshots, pool limits, concurrency and scripted model latency. Exercise cold start, warm reads, send-to-claim, time to first persisted delta, SSE fan-out and replay, approvals, uploads, connector relay and mixed worker load. Sweep 1, 10 and 100 clients plus saturation, with slow readers and cancellation. Use at least five paired runs after warmup. Retain raw distributions, sample counts, error rate, throughput, p50/p95/p99, event-loop lag, queue age, CPU, RSS, query count, lock time, provider calls and cost. Separate provider time from server time.

Proposed gate pending baseline calibration: investigate any regression. Block unexplained p95 or p99 latency or peak RSS growth above 5%, throughput loss above 5%, extra model calls, correctness differences or new errors. Reject inconclusive samples and repeat with enough observations for tail estimates. Set absolute service budgets before rollout. A fast route cannot offset a slow worker.

A missed budget requires a profile. Fix query plans, round trips, algorithms, batching and excessive copies first. Require a Rust feasibility review if a CPU kernel still consumes at least 20% of affected CPU time or causes a reproducible deadline miss. Record the trace, cost of crossing the boundary, alternatives, target hardware and owner. I/O waits alone do not qualify.

Extract a pure typed Python function with bounded inputs, outputs and explicit errors. Keep it as the oracle. Prototype a small safe Rust crate with PyO3 and maturin behind the same contract. Release the GIL for independent CPU work. Keep authorization, secrets, database access and orchestration outside it. Use a separate constrained process for hazardous parsers. Forbid unsafe code in owned kernels, pin Cargo.lock, check licenses and advisories, run fmt, Clippy with warnings denied, tests, fuzzing and differential property tests including malformed inputs, overflow, cancellation and concurrency.

Require supported signed wheels, a tested Python rollback switch, no silent fallback on corrupt input, identical results and either a repeatable 15% end-to-end improvement in the affected metric or recovery of the missed deadline with headroom. Require independent review of native boundaries. Keep Python when the experiment fails. Thresholds are proposals, not benchmark results.

The project grants a tool-specific exception for [Depyler](https://github.com/paiml/depyler) for future evaluation only. Leave it out of installations, builds, automation and runtime dependencies. Any future use requires separate approval and the same profiling, safety, licensing and differential tests described above.

## Rust candidate comments

During the Python port, add a short `# Rust candidate` comment beside each applicable function below and any new CPU hotspot. Name the expensive operation, the benchmark that could justify extraction and the invariant that must survive. Link measurements when available. Remove the comment if profiling rules it out or the kernel moves. These source observations identify where to measure. No speedup has been established.

Example for the future Python resampler

```python
# Rust candidate: benchmark PCM conversion under concurrent calls against the audio deadline.
# Preserve phase and carry incomplete samples across arbitrary chunk boundaries.
```

| Backend source under src/ at the baseline | Comment to carry into the port |
| --- | --- |
| Drover.Adapters.LiveAvatars/AvatarVideo.cs — ConvertRowFullRange and ConvertRowLimitedRange | Rust candidate: per-pixel YUV conversion already uses vectorized paths. Compare frame latency, copies and drops under concurrent streams with an optimized native library first. Preserve color range, stride and odd-width tails. |
| Drover.Server/Voice/Avatars/AvatarPcm.cs — FromCall | Rust candidate: measure 24 to 16 kHz PCM16 conversion CPU and p99 audio delay across concurrent calls. Require identical samples for every split point, including odd byte boundaries and reset. |
| Drover.Engine/Bots/BackgroundKey.cs — Flood and FloodGenerated | Rust candidate: benchmark full-image mask traversal on large uniform and noisy images. Compare peak memory and processing time. Preserve border connectivity, interior detail and transparency. |
| Drover.Engine/Bots/PoseSheet.cs — Profile, ReadCell and Measure | Rust candidate: measure repeated pixel scans per sheet and allocation volume. Compare bounds, cell ordering and pose alignment on sparse and crowded sheets. |
| Drover.Engine/Files/PdfPredictor.cs — UnfilterRow and DecodeTiff | Rust candidate: profile byte reconstruction on large bounded rows inside the isolated preview worker. Preserve decoded bytes, refusal codes and resource limits for truncated and malformed data. |
| Drover.Engine/Files/NativeImagePreview.cs — TryStripPngMetadata | Rust candidate: measure chunk scans and copies on metadata-heavy PNGs. Preserve validity checks, size limits and refusal behavior. Separate scanning time from codec time. |

Keep provider calls, streaming waits, database latency, permission decisions and job orchestration in Python. Measure CPU separately from wall time before marking any additional function.
