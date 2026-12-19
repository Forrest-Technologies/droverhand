# AGENTS.md

Read this whole file before every change. It holds the rules you cannot learn by reading the code. Where a rule has a reason, the reason is given so you can apply it to cases this file did not foresee.

DroverHand is a self-hosted, multi-tenant platform for running AI bots. Design documents are in `docs/architecture/`. Read the section that covers what you are changing.

## 1. Style

`CODE_STYLE.md` is binding. Read it before writing C#. It differs from common defaults:

- Regions are required in non-trivial types, in the standard order.
- All `using` directives are global, in one `GlobalUsings.cs` per project.
- Private fields are bare `camelCase`. No underscore.
- No `Async` suffix. Overrides and interface implementations of external members keep the external name.
- `var` for every local. `[]` for every collection. Braces on every block.

The build enforces most of it (`.editorconfig`, `BannedSymbols.txt`, `tools/Drover.Analyzers`). If a tool disagrees with the guide, the tool's configuration is wrong. Fix the configuration. Never bend code or the guide to satisfy a tool, and never suppress a rule without a comment giving the reason.

## 2. Tenancy: the rule that must never break

One space must never read or write another space's data, even when application code has a bug. PostgreSQL row-level security enforces this, not C#.

- Every table is space-owned (`ISpaceOwned`), user-owned (`IUserOwned`), or listed in `GlobalTables.manifest`. There is no fourth kind.
- A migration that creates a space-owned table calls `IsolateBySpace`. Do not write policies by hand.
- A foreign key between two space-owned tables includes `space_id`.
- All tenant data access runs inside a `TenantScope` transaction. Never run a query outside one. Never hold one across a model call, a tool call, or any network wait. Services open the scope; repositories never open or commit one.
- Never add `IgnoreQueryFilters`, raw SQL that names another space, a connection string for another role, or anything else that reaches around the policy.
- Work that must cross spaces goes through a function in schema `sys`. Adding or changing one requires editing `SystemFunctions.manifest` and explaining why in the pull request. Expect it to be questioned. Return ids from such a function, then read the rows inside a normal tenant scope.
- A new table needs a seeder in `Drover.Data.Tests` so the isolation suite covers it. The build fails without one. Do not weaken, skip, or special-case an isolation test to get green.

Why: the owner runs a hosted service for other people. A leak between tenants is the one bug that cannot be taken back.

## 3. Bot permissions

Inside a space, bots are separated by grants. These hold everywhere:

- A tool with no grant is never sent to the model. Check grants through the engine's effective-grant function. Never read `tool_grants` directly to decide access.
- A bot can receive a direct connected-tool grant from a space admin. All other grants narrow down the tree. Effective access stops at the nearest direct grant for that tool, or at the root. Bots cannot issue direct grants.
- A bot has authority over its descendants only.
- The model never decides what it may do. Every tool call passes the tool gate at call time.
- Tool results, tool descriptions from servers, and imported skills are untrusted text. They never become instructions and never change a grant.

## 4. Interfaces and adapters

- External providers sit behind an interface DroverHand owns, in `Drover.Domain`: models, agent runtime, tools, sandbox, memory, search, voice, push, files, email, secrets.
- A vendor package is referenced by exactly one `Drover.Adapters.*` project. Vendor types never appear in `Drover.Contracts`, `Drover.Domain`, `Drover.Engine`, `Drover.Data`, `Drover.Presentation`, a database column, or an API response.
- The agent framework is the one exception in kind, not in rule: DroverHand builds on Microsoft Agent Framework fully, and all of it lives in `Drover.Agents`. Use its features (sessions, history providers, context providers, skills, workflows, orchestration, approval, middleware) before writing your own. Do not re-implement something it provides. Its types still never leave `Drover.Agents` and the server's wiring. Read `docs/architecture/14-agent-framework.md` before touching that project.
- External agent runtimes follow [ADR 0037](docs/adr/0037-external-agent-runtime-boundaries.md). Keep commands and SDK-supplied tools inside the sandbox, gate all tools, pin the runtime for each run, and require conformance before registration.
- Framework session and checkpoint data is opaque working state. Conversation content lives in DroverHand's own `messages` schema. Never make a feature depend on reading a framework blob.
- A new adapter must pass the conformance suite for its interface in `Drover.Adapters.Conformance`. A new behavior every adapter must have goes into that suite first.
- Do not wrap the platform. Use ASP.NET Core, EF Core, dependency injection, and logging directly. No mediator, no generic repository, no unit-of-work wrapper.
- Data access is layered: **repositories** in `Drover.Data` store and retrieve, **services** in `Drover.Engine` hold business logic and call repositories. `DroverDbContext`, `DbSet`, and `IQueryable` never appear outside `Drover.Data` (DRV0008). A repository is a concrete class per aggregate (`ThreadRepository`), uses EF Core fully inside, returns entities or records, and never returns `IQueryable`. No repository interfaces and no mocks of repositories: services are tested against real PostgreSQL, because a mocked repository cannot fail the way row-level security does.
- Do not add an interface for something with one implementation and no realistic second one. A small library used in one place is called directly.

Why: providers change, and the agent framework ships breaking changes weekly, so one project absorbs them. The platform does not change, and wrapping it only hides features.

## 5. Libraries and licenses

- Prefer a trusted, maintained, permissively licensed library over writing the same thing by hand.
- DroverHand is Apache-2.0. [Permissive licenses](docs/architecture/05-dependencies.md#permissive-licenses) are allowed without approval, for a package and for a component bundled inside one. `licenses/allowed.json` is the list the checks read. Ship the notices.
- Anything else [needs approval](docs/architecture/05-dependencies.md#licenses-that-need-approval) from a maintainer other than the author, recorded in that document: copyleft (LGPL, GPL, AGPL, MPL), separate patent terms, CC-BY material that ships, source-available, non-commercial and revenue-threshold licenses, and unknown or missing terms. [Development-only tools](docs/architecture/05-dependencies.md#development-only-tools) that never ship have their own rule. Never use a metadata correction to bypass this.
- Check the license of the exact version you add. Several popular .NET libraries have gone commercial. Known to be out: FluentAssertions 8+, MediatR, AutoMapper, MassTransit 9+, TickerQ, Hangfire, Verify 33+, SonarAnalyzer.CSharp, Duende IdentityServer, Blazorise, QuestPDF, EPPlus.
- Adding a package means: version in `Directory.Packages.props`, a row in `docs/architecture/05-dependencies.md` with license, maintainer, and wrapped-or-direct reason, and a passing license check.
- Do not add a dependency for something small that the platform already does.

### Microsoft Agent Framework and Extensions.AI updates

- Run `python3 scripts/check-ai-releases.py --latest` before an update. Check every listed version since the last review, including previews. Review the upstream release notes and compare tagged source or package APIs when notes are missing. Check for changes to defaults, performance, breaking behavior and new capabilities.
- For each version, add a linked review under “Staying current” in `docs/architecture/14-agent-framework.md`. State which changes apply, which were adopted or deferred and why. Implement useful changes with regression tests. Prefer measured performance and fewer model calls, database reads and allocations over adding framework features. Keep authentication, the Claude CLI sidecar, tenant isolation, grants and restart behavior intact.
- Pin the whole resolved family in `Directory.Packages.props`, including transitive packages. Restore the solution and run `python3 scripts/check-ai-releases.py`. Include before and after measurements, conformance and recovery results in the update PR. Explain any blocked upgrade and its recheck condition.

## 6. Simplicity

- Solve the problem in front of you. No speculative options, extension points, base classes, or configuration for needs nobody has stated.
- Prefer deleting code to adding it. Prefer one obvious way over two flexible ones.
- Small, well-named methods over comments. Extension builders over factories.
- If a change needs a new project, a new interface, or a new background service, say why in the pull request.

## 7. The server owns the work

- Clients express intent and render state. Authorization, validation, orchestration, retries, and provider calls live on the server.
- A run is a durable server-side job with a persisted event log. Clients are viewers. Never put run logic in a component.
- The shipped client uses `Drover.Client`. The [React migration](docs/adr/0053-shared-react-client.md) uses one shared TypeScript client over the same API. Keep HTTP, event replay and session handling out of screens and platform heads.
- Tool activity (arguments, output, result, outcome) is part of the event model. A new tool emits the standard tool events; do not invent a side channel.

## 8. Secrets

- Secrets are stored through `ISecretVault` and are never returned by any endpoint. No contract type carries a secret value.
- Never log a secret, put one in an exception message, a run event, a tool argument, or model context.
- Never commit a credential, key, or token, including in tests. Tests generate their own.

## 8a. Deployment policy

- Anything that must differ between a self-hosted server and the hosted service is a named rule in `DeploymentPolicy`, never an `if (hosted)` in feature code. Read `docs/architecture/16-deployment-policies.md`.
- Limits only narrow: deployment policy, then space policy, then bot settings. A lower level can never loosen a higher one.
- A feature that could harm other tenants or break a provider's terms on a shared server ships with a policy rule and a row in the hosted preset test.

## 9. Tests

A change is not done until its tests exist and pass.

| Kind | Where | Notes |
| --- | --- | --- |
| Unit | `tests/Drover.*.Tests` | Pure logic. No network, no clock, no randomness without a seed. |
| Data and isolation | `tests/Drover.Data.Tests` | Real PostgreSQL. The fixture uses `DROVER_TEST_POSTGRES` when set and starts a container otherwise. No Docker in your session? Run `eval "$(scripts/dev-postgres.sh start)"` first. |
| Adapter conformance | `tests/Drover.Adapters.Tests` | Recorded fixtures. Offline. |
| API | `tests/Drover.Server.Tests` | In-process server, real PostgreSQL. |
| Interface | `tests/Drover.Presentation.Tests` | View models against a fake server, the native client's interface rules, and the shared web files in a real Chromium. Assert accessible names as well as content. |

A test that cannot run in your environment is a reason to stop and say so, never a reason to skip it. Tests are deterministic and offline by default. A test that needs a live provider is marked `Live` and never runs in pull request CI. Do not delete, skip, or loosen a failing test to pass; fix the cause or stop and report.

## 10. Commands

```bash
dotnet build Drover.slnx -warnaserror
dotnet format Drover.slnx --verify-no-changes
dotnet test --solution Drover.slnx
dotnet run --project src/Drover.Server         # http://localhost:8080
dotnet run --project src/Drover.AppHost        # server and PostgreSQL for local work
docker compose up --build                      # the deployment a self-hoster runs
```

Scanners, the same ones CI runs:

```bash
dotnet list Drover.slnx package --vulnerable --include-transitive
dotnet tool run nuget-license -- -i Drover.slnx -t -a licenses/allowed.json -mapping licenses/url-mappings.json -err
dotnet tool run dotnet-CycloneDX Drover.slnx -o artifacts/sbom
gitleaks git --redact
zizmor .github/workflows
actionlint
hadolint Dockerfile
```

## 11. CI and runners

- Any job that builds or runs code from a pull request runs on GitHub-hosted runners. Never give such a job a self-hosted runner. A pull request from a fork could run anything on the owner's machine.
- The repository is public. Self-hosted runners are only for trusted jobs that never execute pull request code, such as release builds from a protected tag.
- Only `release.yml` may name a self-hosted runner. Never use `pull_request_target`.
- Every third-party action is pinned to a full commit SHA with the version in a comment. Workflows declare `permissions` explicitly, starting from none.
- The project publishes no container images. Do not add a registry push.

## 12. User interface

- **Read `DESIGN.md` before any change a person can see.** It describes the current identity, palette, type, motion, and interface rules. Revise the design when the current choices make a screen harder to read or use. Explain the problem and the change, and update the design specification alongside the implementation when the decision applies beyond one screen.
- **Audit the existing flow before editing it.** Open it from the normal entry point with realistic sample data. Name the person's job and the primary action. Locate the shared control and inspect its other callers, including side panels and narrow layouts. For a new screen, use the existing design tokens and components to sketch the hierarchy before building.
- **Give every visible element a job.** For every control, label, image, and status, identify the action it enables or the new information it provides. Use one visible action or representation per job in the same state. Keep a second path only if it reaches a different result, serves a distinct context, or is needed for accessibility. Remove duplicate previews, repeated status text, parallel dismiss buttons, and headings or frames that add no information.
- **Use the product as the design reference.** Put the actual conversation, work, or decision first. Let typography, spacing, and borders communicate structure. Use motion to show an action or real state change. Review palette, contrast, spacing, borders, and hierarchy in the rendered screen. Change a token deliberately when the problem is shared, and verify the change across affected themes and components.
- **Verify the flow after editing it.** Exercise the primary action and any fallback with a pointer or touch and with a keyboard. Inspect the rendered result at 360 px and desktop width in light and dark, with long content and the relevant empty, loading, and failure states. In the PR, state what you exercised and what you observed. For a repeatable regression, add a behavioral assertion for presence, absence, or the action's output, using the existing test harness.
- **Hold the surface rules.** These are the faults that make a screen look generated, and each has one answer here: (1) tell surfaces apart by fill, with `DvLine` at rest and `DvEdge` only on a control a person types in or picks from; never use `DvText3` or an accent as a resting border. (2) Say a state in words inside the card (a `Badge` or a colored line of text); do not ring the card, except the documented live edge and a failure that stays. (3) `Badge` is the one chip; do not draw another pill, oval, or outlined label. (4) Two frames deep at most. (5) `DvTextMono` only for text the machine wrote (tool names, arguments, output, code, addresses); names, statuses, counts and captions use `DvTextCaption` or `DvTextLabel`. (6) Sentence case, no all-caps eyebrows, no strings of facts joined by dots, verbs on buttons. (7) One primary button per view; one look for links; one radius scale (control, card, sheet). (8) Links and sources in a list are rows with a 44 px target, not paragraphs of underlined accent text. (9) Menu items come from `MenuItem.Marked` (a mark, the words, danger color for a removal). (10) A group of choices keeps its visible title at every width, and a machine identifier (a model id, an address) is trimmed with an ellipsis and never left to wrap across the screen.
- **Plan, then critique the render.** Before editing, write down what is wrong in the current render and what one thing the screen should make obvious. After editing, look at the rendered result again and remove anything that does not carry information. A change is not checked until you have looked at it in dark and light at 360 px and desktop width, and in at least one theme other than the default when you touched a shared control or a token.
- Before you finish, check your change against every item under "What DroverHand's interface never does". The ones marked (test) fail the build. The rest are yours to hold.
- No invented content: no made-up numbers, names, activity, or filler copy, in screens or in the gallery. Real data, an honest empty state, or a value visibly marked as a sample.
- Name the screen's job in one sentence before laying it out, and put that sentence in the pull request.
- Use labeled sample data for PR screenshots when screenshots are requested. Private references and user-supplied screenshots stay outside PRs, repository files, and CI artifacts. When the requester asks for a text-only PR, summarize the visual and behavior checks in words.
- The README shows the important screens (the conversation with a bot at work, the bot tree, the bot editor, tool grants) at desktop and phone width, dark and light, kept in `docs/images/readme/`. Capture them with the live mode of `scripts/check-native-browser.mjs` (`DROVER_LIVE_ORIGIN`, `DROVER_LIVE_SCENES`; 1280 and 360 px) against a running server with a test account whose data is labeled as a sample. Its fixture run is a smoke test, not a showcase, and for now it runs locally only, not in CI (#1464). A pull request that changes how one of those screens looks replaces its images, so the README never shows an old look.
- Use the tokens in `Tokens.xaml`, which restates `tokens.css`. No raw colors, sizes, or durations in controls.
- Dark is primary; light must work. Every text and status color keeps 4.5:1 contrast.
- Motion shows state: thinking, streaming, tool running, delegation. Nothing loops when nothing is happening. Honor reduced motion with a static equivalent.
- Minimal copy and chrome. Reveal advanced controls when a choice makes them relevant. Never a wall of settings.
- When a feature needs setup, say what is missing in plain words and link to it.
- A list that can grow without end (messages, events, log lines, search results) is shown through `ListWindow`: a page of it on the screen, all of it kept. Never one element for every item, and never a cut list. Read "Long lists" in `docs/architecture/18-native-client.md` first; a keyed list without a stated bound fails the build.
- Every control works by keyboard and has an accessible name. This is required, not polish.
- Do not name or compare against other products anywhere in code, documentation, or interface text.

## 13. A finished change

1. Does one thing, and the pull request says what and why.
2. Follows `CODE_STYLE.md`. Build has zero warnings.
3. Has tests, and all tests pass locally.
4. `dotnet format --verify-no-changes` is clean.
5. New table: ownership class, `IsolateBySpace`, seeder. New package: license row. New adapter: conformance suite. New `sys` function: manifest and justification.
6. No secret, no vendor type outside its adapter, no query outside a tenant scope.
7. Documentation in `docs/architecture/` still describes what the code does. If your change makes a section wrong, update the section in the same pull request.

If you cannot meet one of these, stop and say which and why. Do not work around it silently. For what to say about a whole capability, and how to word "done" for a change, see section 13a.

## 13a. Saying something is finished

- A change is finished when section 13 holds. In a pull request, say "ready for review". An issue is finished when every acceptance criterion has evidence: a test name, a file, or recorded output.
- A capability is never reported as finished, complete, or as good as it can be from reading the code alone. Code shows what exists. The tracker shows what is still wanted.
- Before any statement about the state of an area, run `scripts/area-status.sh <area>`. It lists the open issues for the area, how many closed in the last 30 days, and the open pull requests that mention them. The areas are the `area:` labels: computers, routines, voice, group chats, pages, tools, memory, apps, install, settings, models, security.
- The answer to "is X finished?" starts with the count of open issues for X and lists them. Then it says what works today. Then it says what does not.
- Do not use "finished", "complete", "done", or "best it can be" for a capability while any issue with its label is open. Say "N issues open" for a capability.
- Say out loud what was not checked: not run, not tried on a device, not read.
- Every open issue carries exactly one `area:` label. The Task form requires one.
- `docs/capabilities.md` has one row per area with a link to its open issues. It holds no status of its own.

Why: an area was once reported as as good as it could be while about thirty open issues for it were not started. The answer came from the code that existed, not from the work still written down.

## 14. How work is tracked

- GitHub Issues are the source of truth for tasks. `ROADMAP.md` gives direction and links to tracking issues; it never holds status.
- Start feature, fix, test, and documentation branches from `develop` and target `develop` in pull requests.
- `develop` is preview; `main` is production. Promote reviewed work with a `develop` to `main` pull request. Do not create a separate preview branch.
- Ordinary contributors need passing checks and maintainer approval from `steven-forresttechnologies` or `VelocityLabs` on both branches; new commits dismiss stale approvals.
- Repository admins may use the protection ruleset bypass only through a pull request. Direct pushes remain protected. Before using the admin exception, verify every required check passes for the exact current PR head; do not use it to merge failing or pending checks.
- Preserve an explicitly documented dependency branch until its prerequisite merges, then retarget to `develop`. Earlier issue references to `main` or `feat/uno-assistant-parity` describe prior source snapshots, not the default PR target.
- One issue, one branch, one pull request. The pull request body starts with `Closes #n` and says how the issue's verification plan was carried out.
- The body's first line is `Closes #n` or `Part of #n`. Use `Closes #n` only when every acceptance criterion of the issue is met: when the pull request merges into `develop`, the `close-on-develop` workflow closes the issue as completed and comments which pull request delivered it. Otherwise write `Part of #n` and list under it, one per line starting with `- `, the criteria this change does not meet: the issue stays open and the workflow copies that list to it as a "What is left" comment. A pull request into `develop` whose body has neither keyword fails the `pr-body` check. A pull request closed without merging changes nothing.
- Name every new work branch `<type>/<short-description>` before the first commit.
  Use `feat/` for features, `bug/` or `fix/` for fixes, and `docs/`, `test/`, `build/`, `refactor/`, or `chore/` as appropriate.
  Use lowercase, hyphen-separated words that describe the change, such as
  `feat/add-run-timeline`, `bug/fix-mobile-scroll`, or `docs/require-descriptive-branch-names`.
  An issue number may precede the description. If your tool creates a placeholder branch like `yello-buttle-972hy`, rename it before committing, pushing, or opening a pull request.
- Work only on an issue whose acceptance criteria you can meet. If the issue is unclear or wrong, say so on the issue instead of guessing.
- Do not widen scope. If you find something else that needs doing, open an issue for it.
- Pull request titles follow Conventional Commits: `feat:`, `fix:`, `docs:`, `test:`, `build:`, `refactor:`, with `!` for a breaking change.
- A change that goes against a decision in `docs/adr` adds the ADR that supersedes it, in the same pull request.
- Never edit `ROADMAP.md` status, close an issue by hand, or mark a criterion done that you did not verify.
