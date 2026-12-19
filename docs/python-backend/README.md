# Python backend migration proposal

**Implementation in progress. Start with the [restart checklist and verification record](HANDOFF.md).**

To run the Python server the way `docker compose up --build` runs the .NET one, see [running the Python server](self-hosting.md).

Baseline is origin/develop at 3604444d527618238b9cb093561f0b7a3e9581b5. Keep this commit available as the behavioral reference. This is preparation. No runtime, schema, deployment or client change is authorized by this document.

## Backend only

Brian owns all clients, including the local connector and CLI, companion, browser extension, generated SDKs, presentation and device tests. Client projects appear in the ledger only to mark exclusions. Leave client source, builds and release workflows untouched. Backend acceptance uses protocol fixtures against the two servers and requires no client build.

We own the Python backend, workers, sidecars, persistence, server-side security and API compatibility. Supply versioned schemas and synthetic traces. See [server contract checks](wire.md).

Keep Microsoft Agent Framework for Python. No AG-UI work is planned unless Brian identifies a required AG-UI contract. In that case our scope ends at the server adapter over the same governed jobs and persisted events.

## Target and boundaries

Start with one typed Python package and separate ASGI and supervised worker entry points. Propose FastAPI, Pydantic v2, SQLAlchemy 2 async and asyncpg against the existing PostgreSQL schema. Verify transitive licenses before choosing versions or drivers. In particular, psycopg's LGPL conflicts with the repository allowlist. Test prepared statements, cancellation, codecs and pooling. Keep vendor dependencies behind one adapter each. No new broker, database or client-side orchestration. See [engineering rules](engineering.md) and [Rust candidate notes](engineering.md#rust-candidate-comments).

| Source | Target responsibility and required evidence |
| --- | --- |
| Server, Contracts, server-used Shared code | HTTP, stream and socket handlers, strict wire models, transport fixtures and versioned schemas. Compare actual headers, casing, error bodies, limits, ordering, nulls, time zones, decimal and 64-bit precision. |
| Domain, Engine, Data | Pure domain rules, application services, concrete repositories and short transactions. Compare committed rows, audit, files, usage, limits, outbox effects where present and permission denials. |
| Agents (Microsoft.Agents.AI 1.29.0) | Confine Python MAF imports to agents and composition. Map AgentRuntime and GovernedAgentBuilder to framework execution, PostgresChatHistoryProvider to canonical history, recall and instructions to context providers, ToolGate and ToolCallLedger to middleware and durable execution, ChildRunAgent to governed delegation, AgentEventTranslator to persisted events, session and checkpoint stores to versioned working state. |
| Adapters, ClaudeRunner, EngineGate | Port each provider and sidecar, including sign-in, cancellation, streaming, credential broker, Docker socket restrictions, sandbox network containment and resource cleanup. Keep privilege boundaries separate. Run offline conformance and malformed-input cases per adapter. |
| Server/Connectors and Engine/Connectors | Verify pairing, grants, job delivery, revocation, takeover and handback through protocol tests. |
| Backend tests, analyzers, scripts, containers and CI | Replace enforcement and release mechanics, including schema bootstrap and upgrades, preview, self-host, hosted policies, server commands, health, signing and rollback. Prove clean build, install, upgrade and recovery of the backend without the .NET SDK, CLR, NuGet or EF. |

## Baseline checks

Run `python3 docs/python-backend/inventory.py` from the repository root. It checks the ledger against all 46 tracked projects and compares tracked source declarations to the snapshot. Review upstream changes before using `--write` in a clean checkout. Preserve the historical reference as the port progresses.

The snapshot indexes 292 server and seven ClaudeRunner verb registrations, two health checks, 17 hosted service registrations, 26 run event constants and six signal constants. The client synthesizes the reconnected signal. The scanner recognizes current source patterns, keeps route group receivers and relative path expressions, and cannot determine effective URLs, conditional registration, inherited filters or behavior. Cross-check by runtime enumeration before treating any count as coverage. Include non-project sources such as server-used Shared files, sandbox-images and proxy.conf.

Require independent review for authority, isolation, vault continuity, recovery, protocol changes, native boundaries and cutover. Each review should name the exact revision and unresolved tests.

## Order of work and stop conditions

1. **Freeze behavior.** Use [projects.csv](projects.csv) and [surface.csv](surface.csv) as discovery lists. Reconcile actual mapped routes and metadata from EndpointDataSource with development OpenAPI, excluded callbacks, fallback pages, WebSockets, raw listeners, background tasks and every existing backend test. Record each case by stable operation, principal, fixture, preconditions, input, expected response, stored effects, event trace, target test and both commit IDs. Include negative and restart cases. Generate fixtures from synthetic accounts only. Replay on isolated twins with controlled clocks and recorded providers. Normalize generated IDs consistently across responses and effects. Never normalize ordering, authorization or precision. Refresh the delta against develop at each integration.
2. **Prove the hard boundaries first.** Test MAF Python equivalents against real framework calls with a scripted model, including context, compaction, skills, approval suspension, cancellation, token accounting, child runs and crash recovery. Record pinned Python package versions and missing hooks against architecture 14. Block a slice on missing behavior. Do not implement a parallel model loop. Independently prove database isolation and identity and vault conversion on disposable data before any customer traffic.
3. **First vertical slice.** Authenticate, list spaces, open main thread, send, persist and claim, stream text, request approval, disconnect, restart worker, reconnect, decide once, finish and reread history. Repeat with denial, cancellation, cross-space access and a revoked session. Require identical observable effects, no duplicate calls and matching server protocol traces. This is the first integration milestone.
4. **Expand by behavior.** Port account setup, invitations, administration, appearance, configuration, provider OAuth and policy. Cover threads, edits, search, projects, files, cards, memory, instructions, rules, schedules, initiative, usage and delegation. Then server support for tools, MCP, Git, extensions, sandboxes, connectors, screen control, voice, phone, avatars, notifications and push. For each slice port all workers, renewers, sweepers, startup guards and operator commands alongside the endpoints. Compare every existing backend test and add failure injection for timeouts, retries, duplicate delivery and shutdown.
5. **Switch only after rehearsal.** Run offline comparisons and read-only shadow tests on synthetic copies. Never mirror live effects. Drain and fence old writers, jobs, schedules and leases before transferring ownership. Reconcile pending approvals and externally uncertain effects before resuming. Use same-schema canaries only after proving reverse compatibility. Abort on any unexplained difference, isolation failure, missing telemetry or budget breach. Fence new writes, reconcile side effects and roll back to a verified readable state. Never restore over newer writes. Require a tested reverse conversion or keep writes frozen.
6. **Retire backend .NET.** Require zero unmatched operations, jobs, test cases, data paths and backend deployment targets plus independent security and parity review. Scope changes to ADR 0013, ADR 0001, architecture, AGENTS, license checks, SBOM, CI and runbooks to the backend. Preserve shared projects while other consumers depend on them. Retain immutable historical evidence outside the production dependency chain. No shared-beta migration without Steven's explicit decision.
