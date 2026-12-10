# 0039. A connector on a person's own computer uses outbound polling and its own bearer scheme

- Status: Accepted
- Date: 2026-12-08
- Source: issue #661, issue #1533, issue #1534

## Context

People want bots they talk to in DroverHand to run commands, work with files, and delegate tasks to installed local coding agents on their own computers. `ISandboxProvider` models disposable cloud machines owned by a sharing group (`Create`, `Pause`, `Resume`, `Destroy`), which does not fit a person's own machine. Opening an inbound port on a laptop or sharing a user's general API session token with a background daemon would widen the attack surface unnecessarily.

## Decision

A person's computer pairs with one space through a dedicated local connector ([23-local-connector.md](../architecture/23-local-connector.md)):

- **Built-in tools, not a sandbox provider.** Local computer capabilities are exposed as `local.*` built-in tools private to the run's principal, never as an `ISandboxProvider` adapter.
- **Outbound connections only.** The connector initiates every HTTPS request to the server (pair, refresh, state, self-delete, and the job channel `claim`, `heartbeat`, `output`, `result`). No inbound socket is opened on the computer.
- **Isolated `ConnectorBearer` credential.** Connectors authenticate under their own ASP.NET Core opaque bearer scheme (`ConnectorBearer`), separate from `NativeBearer` and the session cookie, with 10-minute access tokens and 30-day refresh tokens renewed on refresh. Every request and refresh verifies space membership and `connectors.credential_stamp` in its own DI scope. No contract type in `Drover.Contracts` carries a token.
- **Single-person ownership and connector-owned switches.** Every connector belongs to one person in one space (enforced by PostgreSQL RLS and `audience_user_id <> sys.everyone()`, cascading on membership removal). Per-computer settings (`allow_routines`, `allow_shared`) start `false` and can only be changed by the computer itself through `PUT /api/connector/state`, never by any `/api/spaces/*` route.
- **One approval per conversation.** The first `local.*` call for a computer in a root conversation waits for that computer's person (`HoldsForAPerson`); the answer is kept per (space, connector, root thread, root bot) and asked again when the conversation becomes shared. After it the grant decides, and taint is a record only. Routines use a computer only with its `allow_routines` switch and an earlier approval of the same root bot; runs a bot starts itself never do.
- **ACP as the local agent leg.** Local coding agents are driven on the machine over Agent Client Protocol (ACP) stdio in layer 3 rather than coupling the server to individual agent CLIs. The server names an agent the computer reported and never sends a command line. The client advertises no file system or terminal, so the agent works with its own tools as the person, and answers each confirmation with the `allow_once` option and never `allow_always`; the approval card says so.

## Alternatives considered

- **Implementing `ISandboxProvider` for a person's machine.** Rejected: sandboxes assume disposable, space-shared lifecycles and server-side creation/destruction, whereas a personal computer is long-lived and strictly private to one member.
- **Reusing `NativeBearer` for connectors.** Rejected: a stolen connector token would be able to call every `/api/spaces/*` endpoint as the user, and revoking one computer would require invalidating a user session.
- **Server-initiated connections or tunnels to the computer.** Rejected: requires inbound ports or relay infrastructure and violates the outbound-only boundary.

## Consequences

- A compromised connector token is confined to `/api/connector/*` for that single computer and ends immediately on deletion, member removal, or stamp rotation.
- Admins and other members cannot list, modify, or remove another member's computer, and the server cannot silently enable routines or shared conversations on a computer.
- In-process job wakes assume one server process, consistent with [22-your-own-computer.md](../architecture/22-your-own-computer.md).

## Reopen when

- DroverHand runs multiple server processes behind a load balancer and needs cross-process job wakes.
- A stable network transport replaces stdio for ACP and fits behind the same tenant and approval boundaries.
