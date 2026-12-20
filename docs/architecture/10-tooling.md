# 10. Tooling

DroverHand enforces style, typing, contract compatibility, tenancy isolation, and supply-chain security automatically in CI.

| Area | Tool | Where |
| --- | --- | --- |
| Python formatting and lint | `ruff format --check`, `ruff check` | `.github/workflows/python-backend.yml` |
| Python static typing | `mypy` (strict, covers `drover/` and `tests/`) | `.github/workflows/python-backend.yml` |
| Python unit, RLS, conformance, contract tests | `pytest` against PostgreSQL 17 + OpenH264 | `.github/workflows/python-backend.yml` |
| Python runtime license and SBOM check | `uv export --format cyclonedx1.5` + `backend/checks/licenses.py` | `.github/workflows/python-backend.yml` |
| Client typecheck, tests, and bundles | `npm run check` (`tsc --noEmit`, `node --test`, Metro) | `.github/workflows/ci.yml` |
| OpenAPI v1 contract and SSE fixtures | `contracts/openapi` (`unittest`) | `.github/workflows/ci.yml` |
| [Migration register](../migration/README.md) coverage and generated pages | `docs/migration/register.py check` and `docs/migration/test_register.py` | `.github/workflows/ci.yml` |
| Voice WebSocket contract fixtures | `node --test contracts/voice/protocol.test.mjs` | `.github/workflows/python-backend.yml` |
| Container vulnerability scan | Grype (`--only-fixed --fail-on high`) | `.github/workflows/python-backend.yml` |
| Dockerfile lint | `hadolint` | `.github/workflows/python-backend.yml`, `.github/workflows/security.yml` |
| Static analysis | CodeQL (`actions`, `javascript-typescript`, `python`) | `.github/workflows/security.yml` |
| Secret scanning | `gitleaks` | `.github/workflows/security.yml` |
| Apple packaging, simulated signing and release workflow rules | `client/apple/tools/test-*.py` with stand-ins for the Apple tools | `.github/workflows/ci.yml` |
| Workflow hardening | `zizmor`, `actionlint` | `.github/workflows/security.yml` |
| PR dependency review | `actions/dependency-review-action` | `.github/workflows/security.yml` |
