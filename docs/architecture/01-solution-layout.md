# 1. Repository and package layout

DroverHand is a typed Python 3.13 server (`backend/`) and a shared React / React Native client (`client/`), governed by versioned HTTP, SSE, and voice contracts (`contracts/`). See [ADR 0058](../adr/0058-droverhand-is-react-clients-and-a-python-server.md).

## Directory layout

```
backend/
  drover/
    accounts/           authentication, sessions, antiforgery, preferences
    agents/             Microsoft Agent Framework integration (framework types stay here)
    approvals.py        tool approval queue and decisions
    bots/               bot definitions, defaults, looks, crew tree
    awareness/          a person's open matters, events and decision log
    catalog/            deployment policy rules, presets (self_hosted, hosted), provider kinds
    claude_runner/      Claude Code CLI sidecar (ADR 0040)
    connectors/         local computer / phone / browser connector protocol
    data/               PostgreSQL pool, TenantScope, migration readiness checks
    decisions/          decision-model adapters and rule judging
    egress/             outbound URL and network policy
    engine_gate/        Docker engine proxy gate for sandboxes
    extensions/         space extensions and bot import/export
    files/              uploads, previews, document reading
    git/                GitHub App / git host integration
    mcp/                MCP tool source client and OAuth
    memory/             bot notes, the memory service interface, its adapters and registry, forget retries
    models/             model connections, discovery, fallbacks, picker
    projects/           project workspaces and shared context
    providers/          LLM adapters and guarded outbound transport
    push/               Web Push (RFC 8291/8292) and opt-in Expo Push
    rules/              before-reply and tool rules
    runs/               durable run ledger, SSE event streams, usage
    sandboxes/          E2B and Docker sandbox providers
    schedules/          cron schedules and initiative dispatch
    schema/             SQL schema history, Python migrations, GlobalTables/SystemFunctions manifests
    signins/            provider sign-in flows and renewal
    spaces.py           space membership and settings
    standalone/         single-container platform entrypoint (upgrade + API + worker)
    threads/            conversations, messages, versions, exports, activity
    upgrade/            one-time upgrade from older installs (backup + secret re-sealing)
    voice/              speech, live voice calls, live avatars (OpenH264), cellular
    web.py              serves the static React browser bundle, manifest, and worker at /
    worker/             background worker host, run executor, loops
  checks/               runtime license checker (licenses.py)
  tests/                unit, PostgreSQL RLS isolation, conformance, API, and contract suites
client/
  src/                  shared React / React Native screens, state, theme tokens, transports
  browser/              static browser bundle build (npm run browser -> client/dist/browser)
  android/              React Native Android host
  apple/                React Native iOS / macOS Catalyst host
  windows/              Windows host and desktop sharing
  linux/                Linux host and desktop sharing
  tests/                client unit, transport, and parity tests
contracts/
  openapi/              v1.json (OpenAPI 3.2.0), typegen, and SSE cursor/replay fixtures
  voice/                live voice & avatar WebSocket protocol fixtures and tests
sandbox-images/         base and desktop sandbox container images
docs/                   architecture, ADRs, self-hosting, and platform deployment guides
```

## Boundaries

- **Tenancy:** every tenant query runs inside `TenantScope` (`backend/drover/data/tenancy.py`), enforced by PostgreSQL row-level security. Cross-space work goes through audited `sys` functions listed in `backend/drover/schema/SystemFunctions.manifest`.
- **Agent framework:** `agent-framework-core` types stay inside `backend/drover/agents` (enforced by `backend/tests/test_architecture.py`).
- **Adapters:** external providers sit behind DroverHand-owned protocols and pass offline conformance suites in `backend/tests/conformance/` against recorded fixtures in `backend/tests/fixtures/adapters/`.
- **Memory service:** `MemoryProvider` (`backend/drover/memory/provider.py`) is the interface. `backend/drover/memory/registry.py` is the one place that reads `Drover__Memory__Provider` and builds the adapter: `mem0.py`, which ships and is the default, or `honcho.py`. `watch.py` tells Status and the bot editor how the service is. No module outside `backend/drover/memory` names a memory service (enforced by `backend/tests/test_architecture.py`).
- **Clients:** `client/` talks exclusively over the v1 HTTP, SSE, and voice WebSocket contracts.
