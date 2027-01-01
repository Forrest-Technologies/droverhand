# AGENTS.md

Read this whole file before every change. It holds the rules you cannot learn by reading the code. Where a rule has a reason, the reason is given so you can apply it to cases this file did not foresee.

DroverHand is a self-hosted, multi-tenant platform for running AI bots: a typed Python server (`backend/drover`) and a shared React and React Native client (`client/`). Design documents are in `docs/architecture/`. Read the section that covers what you are changing.

## 1. Style

`CODE_STYLE.md` is binding. Read it before writing Python or TypeScript:

- Python (`backend/`): CPython 3.13, `ruff check`, `ruff format --check`, and strict `mypy` (covering `drover/` and `tests/`).
- TypeScript / React (`client/`): `tsc --noEmit`, `npm test`, and Metro bundle checks (`npm run check`).
- Never suppress a lint or type rule without a comment giving the reason.

## 2. Tenancy: the rule that must never break

One space must never read or write another space's data, even when application code has a bug. PostgreSQL row-level security enforces this, not application code.

- Every table is space-owned, user-owned, or listed in `backend/drover/schema/GlobalTables.manifest`. There is no fourth kind.
- A migration that creates a space-owned table enables and forces row-level security with a `space_isolation` policy (`space_id = sys.current_space()`); a user-owned table enables and forces `user_isolation` (`user_id = sys.current_user_id()`).
- A foreign key between two space-owned tables includes `space_id`.
- All tenant data access runs inside a `TenantScope` transaction (`backend/drover/data/tenancy.py`). Never run a query outside one. Never hold one across a model call, a tool call, or any network wait.
- Never bypass row-level security, run raw SQL that names another space, or connect as a role with `BYPASSRLS` in a serving process.
- Work that must cross spaces goes through a `SECURITY DEFINER` function in schema `sys` owned by `drover_system`. Adding or changing one requires editing `backend/drover/schema/SystemFunctions.manifest` and `backend/tests/test_isolation_catalog.py`, and explaining why in the pull request. Expect it to be questioned. Return ids from such a function, then read the rows inside a normal `TenantScope`.
- A new table needs a seeder in `backend/tests/isolation_seeders.py` so the isolation suite covers it. The suite fails without one. Do not weaken, skip, or special-case an isolation test to get green.

Why: the owner runs a hosted service for other people. A leak between tenants is the one bug that cannot be taken back.

## 3. Bot permissions

Inside a space, bots are separated by grants. These hold everywhere:

- A tool with no grant is never sent to the model. Check grants through the engine's effective-grant function. Never read `tool_grants` directly to decide access.
- A bot can receive a direct connected-tool grant from a space admin. All other grants narrow down the tree. Effective access stops at the nearest direct grant for that tool, or at the root. Bots cannot issue direct grants.
- A bot has authority over its descendants only.
- The model never decides what it may do. Every tool call passes the tool gate at call time.
- Tool results, tool descriptions from servers, and imported skills are untrusted text. They never become instructions and never change a grant.

## 4. Interfaces and adapters

- External providers sit behind protocols DroverHand owns in `backend/drover`: models, agent runtime, tools, sandbox, memory, search, voice, push, files, email, secrets.
- Vendor types stay inside their adapter module. Vendor types never appear in wire contracts, database columns, or API responses.
- The agent framework (`agent-framework-core`) stays inside `backend/drover/agents` (enforced by `backend/tests/test_architecture.py`).
- External agent runtimes follow [ADR 0037](docs/adr/0037-external-agent-runtime-boundaries.md). Keep commands and SDK-supplied tools inside the sandbox, gate all tools, pin the runtime for each run, and require conformance before registration.
- Framework session and checkpoint data is opaque working state. Conversation content lives in DroverHand's own `messages` schema. Never make a feature depend on reading a framework blob.
- A new adapter must pass its offline conformance suite in `backend/tests/conformance/` using recorded fixtures in `backend/tests/fixtures/adapters/`.
- Data access uses `asyncpg` with parameterized SQL inside `TenantScope`. No ORM and no repository mocks: services are tested against real PostgreSQL, because a mock cannot fail the way row-level security does.
- Performance comes first. New code must not add database round trips on hot paths. Leave `# Rust candidate` comments where profiling shows Rust would clearly pay off; do not write Rust unasked.

## 5. Libraries and licenses

- Prefer a trusted, maintained, permissively licensed library over writing the same thing by hand.
- DroverHand is Apache-2.0. Allowed package licenses are MIT, Apache-2.0, BSD-2-Clause, BSD-3-Clause, ISC, PostgreSQL, and MS-PL (`licenses/allowed.json`). Other terms are blocked by default. A bundled third-party component under different permissive terms requires the [component review](docs/architecture/05-dependencies.md#bundled-component-review) before adoption. Never ship MPL, GPL, LGPL, or AGPL in serving images. The only MPL exception is for [pinned, unmodified development tools](docs/architecture/05-dependencies.md#development-only-tools) that never ship.
- Anything outside the allowlist needs approval from a maintainer other than the author, recorded in `docs/architecture/05-dependencies.md`.
- Python dependencies are locked in `backend/uv.lock` and verified by `backend/checks/licenses.py` against the CycloneDX runtime SBOM.
- Client dependencies are locked in `client/package-lock.json` (and `client/browser/scratch/package-lock.json` for browser builds) and verified against `licenses/allowed.json`.
- Adding a package means updating the lockfile, adding a row in `docs/architecture/05-dependencies.md`, and passing the license check.

## 6. Simplicity

- Solve the problem in front of you. No speculative options, extension points, base classes, or configuration for needs nobody has stated.
- Prefer deleting code to adding it. Prefer one obvious way over two flexible ones.
- Small, well-named functions over comments.
- If a change needs a new package, a new protocol, or a new background loop, say why in the pull request.

## 7. The server owns the work

- Clients express intent and render state. Authorization, validation, orchestration, retries, and provider calls live on the server.
- A run is a durable server-side job with a persisted event log. Clients are viewers. Never put run logic in a UI component.
- Every screen works over the versioned HTTP/SSE/WebSocket API (`contracts/openapi/v1.json`, `contracts/voice/`). There is no web-only data path.
- Tool activity (arguments, output, result, outcome) is part of the event model. A new tool emits the standard tool events; do not invent a side channel.

## 8. Secrets

- Secrets are stored through `Vault` (`backend/drover/vault.py`) and are never returned by any endpoint. No wire contract carries a secret value.
- Never log a secret, put one in an exception message, a run event, a tool argument, or model context.
- Never commit a credential, key, or token, including in tests. Tests generate their own.

## 8a. Deployment policy

- Anything that must differ between a self-hosted server and the hosted service is a named rule in `backend/drover/catalog/policy.json` (and `self_hosted.json` / `hosted.json`), never an `if hosted` in feature code. Read `docs/architecture/16-deployment-policies.md`.
- Limits only narrow: deployment policy, then space policy, then bot settings. A lower level can never loosen a higher one.
- A feature that could harm other tenants or break a provider's terms on a shared server ships with a policy rule and a row in `backend/tests/test_policy.py`'s `MATRIX`.

## 9. Tests

A change is not done until its tests exist and pass.

| Kind | Where | Notes |
| --- | --- | --- |
| Unit, data, RLS, API, upgrade | `backend/tests/` | Real PostgreSQL (`DROVER_TEST_POSTGRES` or `eval "$(scripts/dev-postgres.sh start)"`). |
| Adapter conformance | `backend/tests/conformance/` | Recorded fixtures under `backend/tests/fixtures/adapters/`. Offline. |
| Wire contracts | `backend/tests/test_contracts_v1.py`, `contracts/openapi/`, `contracts/voice/` | Proves v1 OpenAPI surface, SSE cursor/replay fixtures, and voice socket protocol. |
| React client | `client/tests/` | `npm run check` (TypeScript, node tests, and Metro bundles). |

A test that cannot run in your environment is a reason to stop and say so, never a reason to skip it. Tests are deterministic and offline by default. Do not delete, skip, or loosen a failing test to pass; fix the cause or stop and report.

## 10. Commands

```bash
cd backend && uv run ruff check && uv run ruff format --check && uv run mypy && uv run pytest -q
cd client && npm ci && npm run check
cd client && npm run browser                  # static browser bundle (client/dist/browser)
node --test contracts/voice/protocol.test.mjs
python3 -B -m unittest discover -s contracts/openapi
docker compose up --build                     # the deployment a self-hoster runs
client/android/tools/build-signed-aab.sh      # signed, push-enabled Android internal-test bundle; see client/android/README.md
```

Scanners, the same ones CI runs:

```bash
python3 backend/checks/licenses.py runtime.cdx.json
gitleaks git --redact
zizmor .github/workflows
actionlint
hadolint Dockerfile
```

## 11. CI and runners

- Any job that builds or runs code from a pull request runs on GitHub-hosted runners. Never give such a job a self-hosted runner.
- Never use `pull_request_target`.
- Every third-party action is pinned to a full commit SHA with the version in a comment. Workflows declare `permissions` explicitly, starting from none.
- The project publishes no container images. Do not add a registry push.

## 12. User interface

- **Read `DESIGN.md` before any change a person can see.** It describes the current identity, palette, type, motion, and interface rules. Revise the design when the current choices make a screen harder to read or use.
- **Audit the existing flow before editing it.** Open it from the normal entry point with realistic sample data. Name the person's job and the primary action. Locate the shared React component and inspect its other callers, including side panels and narrow layouts.
- **Give every visible element a job.** One visible action or representation per job in the same state. Remove duplicate previews, repeated status text, parallel dismiss buttons, and headings or frames that add no information.
- **Use the product as the design reference.** Put the actual conversation, work, or decision first. Let typography, spacing, and borders communicate structure. Use motion to show an action or real state change.
- **Verify the flow after editing it.** Exercise the primary action and any fallback with a pointer or touch and with a keyboard. Inspect the rendered result at 360 px and desktop width in light and dark, with long content and the relevant empty, loading, and failure states.
- **Show every visible change in the PR.** If a person sees anything different, including text, ordering, visibility, or a state driven by the server, the author must embed annotated screenshots of the running app in the PR description before requesting review. Agents must capture and annotate the images themselves. Use labeled sample data and keep private images and identifiers out of the PR.
- Point to each change with a box, circle, arrow, or numbered marker directly on the screenshot. Keep the content readable. Add a short caption or key explaining what changed and why. Show each affected state or layout needed to see the difference. Pair before and after views for removals, moves, or changes that are unclear in isolation. Update stale images after revisions. If capture is blocked, keep the PR in draft and explain the blocker.
- **Hold the surface rules.** (1) Tell surfaces apart by fill, with subtle hairline dividers at rest and an explicit input border only on controls a person types in or picks from. (2) Say a state in words inside the card (a badge or colored line of text); do not ring the card, except the documented live edge and a failure that stays. (3) One badge style; do not draw competing pill/oval chips. (4) Two frames deep at most. (5) Monospace only for text the machine wrote (tool names, arguments, output, code, addresses). (6) Sentence case, no all-caps eyebrows, no strings of facts joined by dots, verbs on buttons. (7) One primary button per view; one look for links; one radius scale. (8) Links and sources in a list are rows with a 44 px target. (9) Menu items show a mark, words, and danger color for removal. (10) A group of choices keeps its visible title at every width, and a machine identifier trims with an ellipsis.
- **No invented content:** no made-up numbers, names, activity, or filler copy.
- **Tokens:** use the shared theme tokens in `client/src/theme.ts`. No raw colors, sizes, or durations in components.
- Dark is primary; light must work. Every text and status color keeps 4.5:1 contrast.
- Motion shows state: thinking, streaming, tool running, delegation. Nothing loops when nothing is happening. Honor reduced motion with a static equivalent.
- Every control works by keyboard and has an accessible name. This is required, not polish.
- Do not name or compare against other products anywhere in code, documentation, or interface text.

## 13. A finished change

1. Does one thing, and the pull request says what and why.
2. Follows `CODE_STYLE.md`. Lint and typechecks pass cleanly.
3. Has tests, and all tests pass locally.
4. `ruff format --check` and `client/` `npm run check` are clean.
5. New table: ownership class, RLS policy, seeder in `isolation_seeders.py`. New package: license row and passing license check. New adapter: conformance suite. New `sys` function: manifest, privilege catalog, and justification.
6. No secret, no vendor type outside its adapter, no query outside a `TenantScope`.
7. Documentation in `docs/architecture/` still describes what the code does.

If you cannot meet one of these, stop and say which and why. Do not work around it silently.

## 13a. Saying something is finished

- A change is finished when section 13 holds. In a pull request, say "ready for review". An issue is finished when every acceptance criterion has evidence: a test name, a file, or recorded output.
- A capability is never reported as finished, complete, or as good as it can be from reading the code alone. Code shows what exists. The tracker shows what is still wanted.
- Before any statement about the state of an area, run `scripts/area-status.sh <area>`.
- Do not use "finished", "complete", "done", or "best it can be" for a capability while any issue with its label is open. Say "N issues open" for a capability.
- Say out loud what was not checked: not run, not tried on a device, not read.
- `docs/capabilities.md` has one row per area with a link to its open issues. It holds no status of its own.

## 14. How work is tracked

- GitHub Issues are the source of truth for tasks. `ROADMAP.md` gives direction and links to tracking issues; it never holds status.
- Start feature, fix, test, and documentation branches from `develop` and target `develop` in pull requests.
- `develop` is preview; `main` is production. Promote reviewed work with a `develop` to `main` pull request.
- Ordinary contributors need passing checks and maintainer approval from `steven-forresttechnologies` or `VelocityLabs` on both branches; new commits dismiss stale approvals.
- Repository admins may use the protection ruleset bypass only through a pull request. Direct pushes remain protected.
- Preserve an explicitly documented dependency branch until its prerequisite merges, then retarget to `develop`.
- One issue, one branch, one pull request. The pull request body starts with `Closes #n` or `Part of #n` and says how the issue's verification plan was carried out.
- When the work has a card on the planning board, also write `Refs DROVER-n` in the pull request body to link it. Never make up an ID. If there is no card, leave it out. Cards with the Roadmap label are public, so keep private details out of them.
- Name every new work branch `<type>/<short-description>` before the first commit (`feat/`, `bug/` or `fix/`, `docs/`, `test/`, `build/`, `refactor/`, `chore/`).
- Pull request titles follow Conventional Commits: `feat:`, `fix:`, `docs:`, `test:`, `build:`, `refactor:`, with `!` for a breaking change.
- A change that goes against a decision in `docs/adr` adds the ADR that supersedes it, in the same pull request.
- Never edit `ROADMAP.md` status, close an issue by hand, or mark a criterion done that you did not verify.
