# DroverHand architecture

DroverHand runs work on a [Python 3.13 server](../../backend/drover/) and presents it through a [shared React and React Native client](../../client/src/). The browser, mobile and desktop apps use the same [versioned contracts](../../contracts/). [ADR 0058](../adr/0058-droverhand-is-react-clients-and-a-python-server.md) records the choice of stack.

## Follow a message

1. A person sends a message from [Chat](../../client/src/Chat.tsx). The [client API](../../client/src/api.ts) sends the request using the signed-in session and selected space.
2. The [thread routes](../../backend/drover/threads/routes.py) accept the message. The server stores the conversation and queues a run. A run is one bot working on a request.
3. A [worker](../../backend/drover/worker/) executes the run. The [agent integration](../../backend/drover/agents/) handles model interaction. The server checks permissions again when a tool is called and pauses for approval when required.
4. The client reads the [run event stream](../../backend/drover/runs/feed.py) and renders progress. A reconnecting client can resume from a cursor in the stored log. The [replay fixtures](../../contracts/openapi/sse/) exercise that boundary.

For the underlying records, see the [data model](02-data-model.md) and [run lifecycle](03-run-lifecycle.md). [Live voice and avatar calls](../../contracts/voice/) use a separate socket protocol.

## Know which rules apply

- **Space and account access.** Tenant queries run inside [TenantScope](../../backend/drover/data/tenancy.py). Database row-level security enforces isolation. A transaction ends before a model call, tool call or network wait. See [tenancy and permissions](04-tenancy-and-permissions.md) and [isolation checks](../../backend/tests/test_isolation_catalog.py).
- **Bot access.** A space administrator can [grant a connected tool directly](../adr/0028-admins-grant-connected-tools-directly.md). Inherited grants [narrow down the tree](../adr/0005-grants-narrow-down-the-tree.md). Text from imported skills is untrusted and cannot grant access. See [skill files](../adr/0062-a-skill-is-a-skill-md-file.md).
- **Deployment limits.** [Policy rules](16-deployment-policies.md) set the upper bound for space and bot settings. [Sign-in and secrets](08-auth-and-secrets.md) covers account access. The [vault](../../backend/drover/vault.py) protects stored credentials.

## Find the code and the tests

| Task | Start here | Check the change |
| --- | --- | --- |
| Find a package or boundary | [Repository layout](01-solution-layout.md), [server entry point](../../backend/drover/app.py) | [Architecture tests](../../backend/tests/test_architecture.py) |
| Change an API response or event | [HTTP and event contracts](../../contracts/openapi/README.md) | [Server contract tests](../../backend/tests/test_contracts_v1.py), [contract fixtures](../../contracts/openapi/) |
| Change navigation or a screen | [App](../../client/src/App.tsx), [routes](../../client/src/screenRoutes.ts), [design rules](../../DESIGN.md), [design direction](09-design-direction.md) | [Client tests](../../client/tests/), [browser checks](../../client/browser/README.md), [disposable server smoke test](../../client/integration/README.md) |
| Add a provider | [Models](../../backend/drover/models/), [provider adapters](../../backend/drover/providers/), [dependencies and licenses](05-dependencies.md) | [Offline conformance suites](../../backend/tests/conformance/) |
| Deploy or upgrade | [Self-hosting](../self-hosting.md), [deployment and push](13-deployment-and-push.md), [upgrades](../python-backend/upgrade.md) | [Compose configuration](../../compose.yaml), [server tests](../../backend/tests/) |

For platform builds, see the [browser](../../client/browser/README.md), [Android](../../client/android/README.md), [Apple](../../client/apple/README.md), [Windows](../../client/windows/README.md) and [Linux](../../client/linux/README.md) guides. The [Android companion](24-android-companion.md) shares a phone's screen as a connector.

## Explore a subsystem

The [project board design](26-project-boards.md) covers shared work, bot runs and repository events.

Some design chapters include earlier implementation examples or proposals. Use the source links below for current package names and the [decision records](../adr/README.md) for changes in direction.

| Subject | Design notes | Implementation |
| --- | --- | --- |
| Models and runtimes | [Model providers](15-model-providers.md), [agent framework](14-agent-framework.md) | [Provider sign-in](../../backend/drover/signins/), [agents](../../backend/drover/agents/) |
| Tool access | [Tool connections](06-mcp.md), [extensions and bot files](17-extensions.md), [Git hosts](20-git-hosts.md) | [MCP](../../backend/drover/mcp/), [extensions](../../backend/drover/extensions/), [Git](../../backend/drover/git/) |
| Bot computers | [Sandboxes](07-sandbox.md) | [Sandbox providers](../../backend/drover/sandboxes/), [engine gate](../../backend/drover/engine_gate/) |
| Shared devices | [Screen access](22-your-own-computer.md), [pairing](23-local-connector.md), [screen pilot](25-screen-pilot.md) | [Connectors](../../backend/drover/connectors/), [desktop screen](../../backend/drover/desktop_screen/) |
| Voice | [Outbound phone calls](21-phone-calls.md) | [Voice services](../../backend/drover/voice/), [client call lifecycle](../../client/src/call/README.md) |
| Context and scheduled work | [Run context](03-run-lifecycle.md), [storage](02-data-model.md) | [Knowledge](../../backend/drover/knowledge/), [memory](../../backend/drover/memory/), [routines](../../backend/drover/schedules/) |

## Working in the repository

Read the [contributor rules](../../AGENTS.md), [code style](../../CODE_STYLE.md) and [tooling guide](10-tooling.md). Use the [capability guide](../capabilities.md) to find related issues.

The [original build plan](11-phase-0-plan.md), [risk assessment](12-risks.md) and [earlier client notes](18-native-client.md) provide historical context. [Chat channels](19-chat-channels.md) describes a proposed design.
