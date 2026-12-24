# Code Style

DroverHand's server is typed Python 3.13 (`backend/drover`) and its client is TypeScript / React (`client/`).

## Python (`backend/`)

- **Formatter and linter:** `ruff format` and `ruff check` (configured in `backend/pyproject.toml`). Line length is 100.
- **Type checking:** strict `mypy` with zero arguments (`cd backend && uv run mypy`). Every function and test is typed. Do not use `# type: ignore` without an explanation.
- **Data access:** parameterized `asyncpg` SQL inside `TenantScope`. Never format SQL with f-strings or string concatenation for values. The one exception is the tenant identity that travels with a scope's `BEGIN` (`_identity` in `backend/drover/data/tenancy.py`), which writes only `UUID` objects into the text; do not add another. Never hold a `TenantScope` open across a network call.
- **Wire models:** Pydantic v2 models with camelCase wire field names matching `contracts/openapi/v1.json`. Never include secrets in a wire model or `__repr__`.
- **Errors:** raise `drover.http.Problem(status, title)` for HTTP errors; never leak stack traces or internal identifiers.
- **Performance:** avoid extra database round trips on hot paths. Mark profiled CPU hotspots with `# Rust candidate: <operation, benchmark, invariant>`.
- **Architecture boundaries:** keep `agent-framework-core` inside `drover/agents` and vendor types inside their adapter modules (`backend/tests/test_architecture.py` enforces this).

## TypeScript / React (`client/`)

- **Type checking:** strict TypeScript (`npm run typecheck` / `tsc --noEmit`).
- **Tests and bundles:** `npm run check` runs typecheck, `node --test tests/*.mjs`, and all Metro bundle targets.
- **Browser build:** `npm run browser` builds `client/dist/browser` via `client/browser/build.mjs` and checks scratch dependencies against `licenses/allowed.json`.
- **Tokens:** use shared theme tokens from `client/src/theme.ts`; avoid hardcoded colors, spacing, or durations in components.
- **Boundaries:** clients express intent and render state over the v1 HTTP, SSE, and voice WebSocket contracts; run orchestration stays on the server.
