# 0055. The server is written in Python, on the same wire contract, schema and agent framework

- Status: Proposed in its pull request
- Date: 2026-12-19
- Source: [issue 1834](https://github.com/Forrest-Technologies/droverhand/issues/1834), [pull request 1835](https://github.com/Forrest-Technologies/droverhand/pull/1835), [docs/python-backend](../python-backend/README.md)
- Supersedes [0013](0013-track-the-newest-generally-available-dotnet.md) for the server, and [0001](0001-build-on-agent-framework-in-one-project.md) and [0024](0024-providers-are-compiled-in-adapters.md) where they name C# projects and registration calls. The data layer is [0056](0056-the-python-server-writes-its-own-sql-in-the-tenant-scope.md).

## Context

The owner authorized porting the backend from .NET to Python while keeping Microsoft Agent Framework and every server behavior. The clients, including the local connector, the companion and the browser extension, belong to another maintainer and are not ported, so the server must answer them exactly as the .NET server does. A port replaces the runtime 0013 chose and the project names 0001 and 0024 are written in.

## Decision

- The server, its workers and its sidecars (the Claude runner and the engine gate) are one typed Python package, `backend/drover`, on CPython 3.13: FastAPI and Pydantic v2 for HTTP and wire models, asyncpg against the existing PostgreSQL schema ([0056](0056-the-python-server-writes-its-own-sql-in-the-tenant-scope.md)), and Microsoft Agent Framework for Python (`agent-framework-core` 1.29.0, the version of `Microsoft.Agents.AI` the .NET server runs). The API and the worker are separate entry points and separate compose services.
- uv locks the full dependency graph and installs it frozen. The interpreter is pinned to 3.13 and the base image by digest. Ruff, strict mypy and pytest with warnings as errors gate every change (`.github/workflows/python-backend.yml`).
- The wire contract does not change: routes, media types, errors, headers, casing, nulls, precision, stream order and replay are as the .NET server serves them ([wire.md](../python-backend/wire.md)). Logic and performance fixes are allowed. The differences kept on purpose are listed in [HANDOFF.md](../python-backend/HANDOFF.md).
- Framework types stay in `drover/agents`, except in three modules a test names (`providers/fixed.py`, `providers/openai_compatible.py`, `signins/runner.py`). The Claude runner and the engine gate import nothing of the server outside their own packages. `backend/tests/test_architecture.py` fails on any other import.
- A provider is a module of the package, reviewed and shipped with the server. The server loads no provider code at run time. The kinds it offers are described in `drover/catalog/kinds.json` and filtered by the deployment policy; every outbound address is checked at connect time in `providers/transport.py`.
- Only licenses on the allowlist in AGENTS.md ship. `backend/checks/licenses.py` checks every locked wheel and each compiled part a wheel carries, by exact version. MPL ships nowhere; certifi and pathspec are allowed in the development environment only, and the check refuses them in a serving image. Live avatar video is decoded with OpenH264 2.6.0 (BSD-2-Clause), built from a pinned commit by `backend/build-openh264.sh`, in the API image only.
- Performance comes first. Both servers are measured on the same hardware, data and load ([engineering.md](../python-backend/engineering.md)). A CPU hotspot carries a `# Rust candidate` comment naming the operation, the benchmark and the invariant to keep. Code moves to Rust only when profiling meets the rule in engineering.md, and the Python function stays as the oracle.
- The .NET server stays the reference until the port is verified. `compose.yaml` runs it unchanged; `compose.python.yaml` runs the Python server as its own compose project, with its own database and volumes. Retiring the .NET backend is a later step, after independent security and parity review. Superseded by [0057](0057-compose-runs-the-python-server-and-upgrades-dotnet-installs.md): `compose.yaml` now runs the Python server and upgrades a .NET install in place.

## Alternatives considered

- Keep the .NET server. Rejected by the owner, who authorized the port.
- Write the model loop without the framework. Rejected: the plan forbids a parallel model loop, and a slice with missing framework behavior is blocked instead.
- PyAV for avatar video. Rejected: its wheels bundle GPL x264 and x265.
- Replace the services in `compose.yaml`. Rejected: it removes the reference, and an existing .NET database would start under a server whose keys cannot read it.
- An AG-UI adapter. Not built: added only for a consumer that requires it.

## Consequences

- Until the .NET backend is retired, two servers exist, and server changes on `develop` must be carried into the port.
- Existing sign-ins do not carry over. The owner chose reauthentication and re-pairing for browser cookies and for native and connector refresh, to be announced before cutover. Stored secrets and the Web Push key are converted offline, because the Python server cannot read the .NET key ring: for compose installs by the `upgrade` service ([0057](0057-compose-runs-the-python-server-and-upgrades-dotnet-installs.md)), and for rehearsals by `backend/cutover`.
- The C# tooling does not cover `backend/`: the build, the analyzers, `Directory.Packages.props`, the NuGet license check, and `scripts/check-ai-releases.py`, which checks NuGet only. `backend/tests` has no shared adapter conformance suite like `Drover.Adapters.Conformance`. The 2 GB image build budget of [0009](0009-build-from-source-no-images.md) is enforced in `ci.yml` for the .NET image only.
- What the superseded records still hold:
  - 0013 still holds for the clients and for the .NET reference server.
  - 0001 holds except the project name: the framework is used fully, its types stay in one place, its storage abstractions are implemented on PostgreSQL, governance runs through its middleware, conversation content lives in DroverHand's schema, and sessions and checkpoints are opaque working state.
  - 0024 holds except `Drover.Adapters.*` and `AddModelProvider<TProvider>`: no provider code is loaded at run time, a new provider is a pull request or a private build, and the operator chooses kinds through `ModelProviders` and `AllowedModelProviderKinds`.
- Unchanged: tenancy in PostgreSQL ([0002](0002-isolation-in-postgresql.md), mechanism in 0056), durable runs (0004), grants that narrow down the tree and the tool gate (0005, 0028), credentials (0006), deployment policy (0012), adapters behind interfaces DroverHand owns, external runtimes (0037), the connector's own bearer scheme (0039), and the Claude runner (0040), now `backend/drover/claude_runner`.

## Reopen when

A framework capability the server depends on exists for .NET and not for Python, with no replacement. Or the measured budget in engineering.md is missed and neither profiling nor a Rust kernel recovers it. Or parity review finds a difference the clients cannot accept.
