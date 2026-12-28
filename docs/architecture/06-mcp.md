# 6. MCP connections

Remote HTTP servers first. The adapter is `Drover.Adapters.Mcp`, built on the official C# SDK 2.4 (Apache-2.0), which targets spec revision 2026-07-28 and falls back to older servers on its own (verified).

## Shared React editor and Python v1

Connections → Tools lists the servers for the active space. Owners and admins can add a server, change trust or protocol, replace a shared header, discover tools, accept a changed definition for all bots, or remove a server. A different name, address, authentication method or sign-in scope needs a new connection. Owners and admins can assign the connection to bots here or in Crew.

Bot access starts with the connection’s current tools. After discovery, both editors offer Off, Ask and Allow for the group. Ask follows the bot’s approval settings and can permit some calls without prompting. Allow uses the highest permitted grant per tool. The administrator reviews changes before saving. Advanced shows individual grants, including mixed settings. Missing tools keep their saved grants. A newly discovered tool receives no grant from a previous assignment.

A material change pauses the tool for the space. Crew and Connections offer **Review tool changes** above the individual controls. The review covers all available, paused tools for that connection across the space. An admin can expand individual comparisons and accept the displayed list once, or use the individual tool screen to accept just one.

Bots picked during creation default to Ask and stay in the open form as a draft through sign-in and discovery. The administrator saves access after seeing the discovered scope. The editor reads one page of bots plus explicit selections, with two access reads at a time. It matches connection and tool IDs, states and definition hashes. Before each write it checks the bot’s current listing against the reviewed group and sends only changed grants to the v1 batch endpoint. Each bot saves atomically. A failed save rechecks that bot and keeps the draft only if the snapshot is unchanged. Retrying leaves confirmed bots and the saved connection alone.

Creating a connection discovers tools unless sign-in is needed. The list reload reads stored connections. Discover tools and Refresh tools post to the selected server’s refresh endpoint. An unsuccessful discovery can still return saved tools. A successful tool sign-in also refreshes the catalog. Signing out leaves grants and review decisions in place. Review compares the last accepted and current definitions, including the server’s read-only or destructive hint. Older pending comparisons mark missing hints as unknown and need one explicit decision.

Any member can sign in and remove their own sign-in on a personal connection, and can add or replace their own header key on a personal header connection. A shared account or shared header requires an owner or admin. The browser opens the authorization page separately. After the Python callback, the returning tab tells the editor to check the session again. The person can also check manually. Android listens for an app link during sign-in. Apple uses a system authentication session. Both submit the one-use ticket to the finish endpoint, check the returned space and connection, and reload the saved status and tools. Leaving the editor ends its listener. A lost native return requires starting again.

## What is built

Built and tested: the `IToolSource` interface and its conformance suite; the adapter with automatic protocol choice, the per-connection override, and both client lifetimes; no-auth, header, and OAuth connections (discovery, client identity in the spec's order, the callback bridge, tokens in the vault, renewal on demand and ahead of time in the background, `needs_reconnect`, per-user and space credentials); the catalog with definition pinning, the kept reviewed definition, and the confirmation of a review; per-principal credential lookup; the trust record; the result size limit; the bound on what a server may send; the connections API at `/api/spaces/{spaceId}/tool-connections`; the tool connections screen at `/tools` (add, check, sign in, review a changed tool, replace a header, remove).

Not built yet, and described below as the design: handing a callback to another server instance (see "The browser round trip"); a signal or push when a sign-in needs to be made again (the connection's sign-in state says so, and the bot is told); refreshing a catalog on its time-to-live, hourly, or on a server's notification (today it is listed when a connection is added and when an admin presses refresh); saving a result that was cut as a file; the connection's status after a failed call (a failed listing sets it; a failed call is reported to the model and logged); a way for a person to change a tool's sensitivity.

Details the first build settled:

- **A slug never holds two underscores in a row.** Two of them separate a connection from its tool in the name a model sees, so a slug is squeezed, trimmed, cut to length and trimmed again: no two connections can produce the same model-visible name and have one of them silently dropped.
- **A setting left out of a change is not changed.** `PUT` on a connection changes the trust level or the protocol mode that is given, and leaves the other as it was.
- **Each connection has its own circuit.** A tool server that stops answering pauses the calls of the connections that reach it, not every space's calls to that server. The circuit is keyed by the connection and the address; the key holds no credential and no name a person chose.
- **A header a connection may not set** is any that belongs to the transport or would disguise the request: `Host`, `Content-Length`, `Content-Type`, `Transfer-Encoding`, `Connection`, `Cookie`, `Accept`, the protocol's own two, `Proxy-Authorization`, `Origin`, `User-Agent`, `Upgrade`, `TE`, `Expect`, `Last-Event-ID`, and anything starting with `X-Forwarded-`.
- **A header credential is one secret.** The header's name and value are stored together in the vault, so the row holds only a secret id and the API never returns either part. A connection may not set a header that belongs to the transport (`Host`, `Content-Length`, `Cookie`, the protocol's own headers, and the like), and an address with a user name or password in it is refused.
- **An address holds no key.** A connection's address is stored as typed and shown to every member, so an address with anything after the path (a `?` or a `#`) is refused, with a message that says a key belongs in a header. The message does not repeat the address.
- **A kept session never outlives the state it was opened under.** When a header is replaced, the protocol setting changes, a sign-in is removed, or the connection is removed, the service tells the tool source to let go of everything it keeps for that connection (`IToolSource.Forget`), after the change is committed. A session the server refuses with 401 is closed too. So the first call after a change uses the new credential. Known limit: this reaches the sessions of this server instance; another instance's session lasts until it is refused or has been idle for ten minutes.
- **Limits on what a server can make DroverHand keep or read.** Two deployment policy rules ([16-deployment-policies.md](16-deployment-policies.md)): `MaxToolResponseBytes` bounds every response body the adapter reads, counted as it streams, so a server cannot make DroverHand hold an answer of any size (the call fails as "too large"); `MaxToolsPerConnection` bounds the catalog, and listing stops at it and after 100 pages. A description is stored up to 8,000 characters; a tool whose input schema is not an object, or is larger than 64 KB, is not stored.
- **A trusted server can identify read-only tools.** DroverHand treats a tool as read-only when the admin trusts its connection and its reviewed definition says `readOnlyHint: true` without a destructive hint. Other server tools are treated as writes. Ask follows the bot’s approval settings. DroverHand never repeats a server tool after a restart based on its annotations.
- **A tool call is sent once.** When a session of the older generation is gone, listing is tried again on a new session, because listing changes nothing. A call is not: the server may have acted before the session dropped. The call fails, the model is told, and the next call opens a new session. The same holds when a kept connection fails at the socket: a server that closed an idle pooled connection, or is no longer listening, answers a request with a connection reset or refused. The kept session is closed, and a request that is safe to repeat, such as listing, is sent again on a new connection, once; a second failure is reported as it is. A tool call is never repeated, even here, where the request most likely never reached the server.
- **An approval covers one definition.** A call's row keeps the definition hash of its tool when the call was asked for. If the tool changes and an admin accepts the change while the call waits for its yes, the gate refuses the approved call and tells the model the tool changed, so the model asks again and the person answers about the tool as it now is.
- **The definition hash covers each field separately.** It is the hash of the stored name, title, description, schema, and annotations as a JSON array, so text cannot move between fields without changing it.
- **A material change pauses existing grants.** The tool stays out of runs so the model never sees unreviewed text. A second change keeps the original accepted snapshot. Returning to an equivalent accepted definition clears the pause when the saved comparison includes the prior safety hint.
- **One decision covers only the versions shown.** An owner or admin posts tool IDs and definition hashes to `POST .../tool-connections/{id}/tools/review`. The server locks the listed tools in ID order and rejects the entire request if any version changed, disappeared, belongs to a different connection or is no longer pending. A conflict requires another review. The individual `POST .../tool-connections/{id}/tools/{toolId}/review` remains available. Both preserve every bot’s grant and leave new tools off.
- **The credential goes to the address that was saved, and nowhere else.** The adapter's client follows no redirects, so a header is never carried to another host. A connection with a header must be `https`, unless the space allows private addresses (a server on the operator's own network).
- **Sign-in settled these.**
  - `DROVER_PUBLIC_URL` (or `Drover:PublicUrl`) must be set to the address people open Drover at; `compose.proxy.yaml` sets it. The redirect address is `{public-url}/oauth/mcp/callback`, and it cannot be taken from a request, because a request's host is whatever the sender says. Without the setting, a sign-in connection is refused with a message that names it.
  - The tool source receives a sign-in as three things: who this server is (client id, optional secret, client document address), two functions that read and write one credential's token set, and optionally a function that asks a person. The token set is the protocol library's own, stored as one vault secret per credential; the engine does not interpret it, except to find the token values so they are scrubbed from whatever the tool server returns, renewed ones included.
  - **Where credentials may go is checked on every request, whatever a discovery document says.** Every request of a sign-in (discovery, registration, token exchange, renewal) is made by the same checked outbound client as tool calls: the space's private-address rule applies, no redirect is followed, and responses are bounded. On top of that, a guard refuses any request that carries an access token to an origin other than the tool server's own, and any `http` request made for a connection saved as `https`. So a document cannot move a code, a refresh token, or a client secret onto plain `http`, or an access token to another host. The address a person is sent to must be `https`, or `http` only where the connection itself is.
  - **The MCP address is the resource, not the issuer.** Sign-in reads the server's challenge and protected-resource document, then the named sign-in service. The authorize and token requests carry that resource and the scopes the server named, plus `offline_access` when the service supports it. A person adding a server does not enter scopes. A client id the admin typed in stays pinned to its issuer; otherwise DroverHand uses its client document when the service reads one, and registers itself only when it must. Registration asks only for grants the service lists.
  - **A long-lived access token is stored.** Some sign-in services issue an access token that lasts years and no refresh token. DroverHand keeps a lifetime of up to ten years. A longer lifetime is refused.
  - **A client id is pinned to the sign-in service that gave it out.** A connection with a client id must name that service (its issuer), and signs in and renews with it only. The tool server's documents say which services it accepts and are its own to change; if they stop naming the pinned one, nothing is sent anywhere and the failure says so. Without the pin, an admin's client secret, the code and its proof key, and the refresh token would follow the documents wherever they point. A connection with no client id registers itself with whatever service the tool server names, and has no secret of the admin's to lose.
  - **Only a refusal ends a sign-in.** The protocol library answers a failed renewal by asking for a new sign-in, whether the sign-in service refused the refresh token or was down. The adapter reads the service's answer itself: 400 or 401 means the refresh token is no good, and the sign-in is marked `needs_reconnect`; anything else (500, 503, 429, no answer) fails the call and leaves the sign-in as it was. A 403 from the tool server for one tool means the signed-in account may not use it, and is reported as that.
  - **Each use reads and writes the tokens through its own functions**, also on a kept session, which outlives the use that opened it. So the caller of every call knows the tokens that were sent for it and scrubs them from the result, and renewed tokens are stored as the person that call acts for.
  - **One use at a time renews a credential's tokens.** A refresh token often works once. Uses that find the access token run out wait for the first one to renew it and then read the new tokens, so parallel tool calls do not spend the same refresh token and strand the credential.
  - **Sign-ins are renewed ahead of time.** A background pass looks for active sign-ins whose access token is about to run out and renews each with one tool listing. Three deployment policy rules set its size: how many a pass tries (`MaxToolSignInRenewalsPerPass`), how many passes an hour (`MaxToolSignInRenewalPassesPerHour`), and how many minutes ahead (`MaxToolSignInRenewalLeadMinutes`). Finding the sign-ins crosses spaces, so it goes through `sys.tool_sign_ins_running_out`, which returns ids and no secret id. Each is then renewed inside its own space's tenant scope as the person it belongs to, through the same vault-backed functions a run uses; a sign-in shared by the space is renewed with the space set and no person. A sign-in that can no longer be renewed is marked `needs_reconnect` then. One with no refresh token is used until the tool server refuses it.
  - **One tool server that is down does not take the passes.** A sign-in that was tried and not renewed is noted (`renew_attempted_at`) and left out for a third of the lead (five minutes of fifteen), so it is tried again before its tokens run out; those never tried come first. When one sign-in of a connection fails for a reason that is the server's, the rest of that connection's sign-ins in the same pass are noted and skipped without being tried, and one renewal may take twenty seconds at most. A sign-in that cannot even be prepared fails by itself and the pass goes on. A pass reports how many sign-ins got new tokens, not how many it looked at. One server instance is assumed, as for the callback.
  - **One space with many sign-ins does not take the passes either.** The spaces take turns: a pass takes one sign-in from each space before it takes a second from any. And a sign-in is renewed in the background at most once in the lead (`renewed_at`): tokens that last less than the lead would otherwise be due again at every pass for as long as the sign-in exists. Such tokens do run out between two renewals; the next use renews them on demand, as it always could. With `AllowToolConnections` off a pass does nothing.
  - **A connection holds one credential for an audience.** The two places that add one (a sign-in's first tokens, a replaced header) take a lock on that connection and audience first, so two requests at once store one credential and not two.
  - **A sign-in in progress never shares a session.** It gets a client of its own that is closed when it ends. A kept session is keyed by connection and credential, and asks nobody: when its tokens stop working the call fails with "sign-in required".
  - **When tokens stop working in a run**, the credential is marked `needs_reconnect`, the model is told the connection needs a new sign-in, and the next use says so at once without trying the dead tokens. The connection's own status is untouched: one person's sign-in says nothing about the server. Signing in again mends it.
  - **Who may sign in.** On a `per_user` connection, any member, for themself. On a `space` connection, an admin only, because every bot run in the space then acts as that account. The same split applies to removing a sign-in, and to adding or replacing a header key.
  - **The catalog of a `per_user` connection only grows from a listing.** A tool one person's listing lacks is not marked missing, since another person may still be shown it.
  - **The web host does not log request lines.** The callback's query carries the one-time code. The code is useless without the proof key, which never leaves this server, but a credential does not belong in a log.
  - **Removing a connection takes every sign-in to it**, not only the ones the remover can see. A person's own tokens are invisible to anybody else's transaction, so `sys.forget_tool_credentials` deletes the credential rows and their secrets for that one connection, in the remover's own space only, and returns how many ([04-tenancy-and-permissions.md](04-tenancy-and-permissions.md)).
- **Removing a connection keeps its history.** Tool calls of past runs point at the catalog rows, so removal deletes the grants and the credential (and its secret), marks the tools `missing`, and disables the connection, which every reader then treats as gone.
- **A session's outbound rule is the one it was opened under.** A kept session of the older protocol generation makes its requests under the space's private-address rule as it was when the session was opened. A changed rule applies from the next session, at most ten idle minutes later.

## Two protocol generations, stateless preferred

MCP has two generations in use. DroverHand supports both and prefers the newer one.

| Generation | Spec revisions | Shape |
| --- | --- | --- |
| **Stateless** | 2026-07-28 and later | No handshake and no session. Each request stands alone. Capabilities come from a discovery request. |
| **Session-based** | 2025-11-25 and earlier | An `initialize` handshake, usually a session id, and a long-lived stream for notifications. Transport is Streamable HTTP, or the older HTTP with SSE. |

How DroverHand chooses, per connection (behavior verified in the SDK at 2.4.0):

| Setting | Behavior |
| --- | --- |
| **Automatic** (default) | Try stateless first. If the server does not speak it, fall back to the handshake, and from Streamable HTTP to the older transport. The SDK does this itself when no protocol version is forced. |
| Stateless only | Force the current revision. A server that cannot do it fails with a clear message. For operators who want no session state anywhere. |
| Session-based only | Force a legacy revision. An escape hatch for a server that misbehaves when probed. |

After the first connection DroverHand stores what was negotiated (protocol version, and whether a session was issued) on the connection and shows it as a small badge: "stateless" or "session-based". The choice is cached per server, as the spec recommends, and re-checked when a connection is edited or fails.

What differs by generation, and what DroverHand does:

| Concern | Stateless | Session-based |
| --- | --- | --- |
| Client lifetime | Created per use. Cheap: one discovery request, cached. No connection is held between calls. | One client is cached per connection and credential, with idle eviction. Recreated when the server reports the session gone. |
| Tool list changes | List results carry a time-to-live; DroverHand refreshes the catalog when it lapses. A subscription stream is optional and added later; the SDK has no high-level helper for it yet. | Notifications on the session's stream while the cached client is alive, plus the same hourly refresh |
| A server asking the user a question | Arrives as an "input required" result that the SDK resolves and retries | A server-initiated request on the session |
| Cancel | Closing the response stream | A cancel notification |
| Scaling DroverHand to several instances | Nothing to share between instances | A session lives in one instance; another instance simply opens its own |

Stateless is preferred because it has no connection to keep alive, nothing to lose on a restart, and nothing that pins a tool server to one DroverHand instance.

## Who owns what

| Thing | Owner | Reason |
| --- | --- | --- |
| Connection definition: URL, auth style, name | Space | Admins curate which servers exist |
| Tool catalog for a connection | Space | Grants reference it |
| Grant to use a tool | Bot | Per bot, per tool |
| Credential | Space, or one user | See below |

**Credentials never belong to a bot.** A bot is a set of grants, not an identity. If bots held sign-ins, a child bot could end up with a credential its parent lacks, and "who is this acting as" would have no answer.

Each connection has a `credential_scope`:

| Scope | Meaning | Default for |
| --- | --- | --- |
| `per_user` | Each person signs in themself, or adds their own header key. A run uses the credential of its principal and nobody else's. | OAuth, and a new header connection |
| `space` | One credential shared by everyone in the space | No-auth, and a header or OAuth connection an admin marks as shared |

An admin can set an OAuth or header connection to `space` on purpose (a shared service account or a shared key). The UI says plainly that every bot run in the space will act as that account. A shared space does not share one mailbox token unless an admin chose that.

### How a bot acting for one user cannot use another's sign-in

1. Every run has a `principal_user_id`, fixed at creation and inherited by child runs.
2. The worker's database transactions carry that user id.
3. `tool_connection_credentials` and `secrets` carry an audience: the database returns a per-user row only inside that user's transactions ([04-tenancy-and-permissions.md](04-tenancy-and-permissions.md)).
4. The credential lookup has no fallback. If the principal has no credential, the tool call returns "this connection needs you to sign in", and the user sees a connect prompt.

Step 3 means a coding mistake in step 4 still cannot fetch someone else's token.

## The three auth styles

### No auth

Save the URL. DroverHand lists tools immediately.

### Header or API key

The admin enters a header name and value. The value goes to the vault and is never returned by the API; the UI shows only "set" and a replace button. The adapter adds the header to each request.

### OAuth

What the SDK does (verified in source): protected resource metadata discovery, authorization server discovery through both standard forms, PKCE with S256, resource indicators, client ID metadata documents, dynamic client registration as fallback, pre-registered clients, token refresh, scope step-up, and issuer validation.

What DroverHand adds:

| Piece | Design |
| --- | --- |
| Client identity | In priority order, following the spec: a client id the admin typed in; else a client ID metadata document that DroverHand serves at `{public-url}/oauth/client.json`; else dynamic registration; else ask the admin for a client id. The metadata document needs a public HTTPS address, so a server on `localhost` uses dynamic registration. |
| Redirect address | `{public-url}/oauth/mcp/callback` on the DroverHand server, for every client, unless the sign-in service refuses it (next row). For a browser client the callback answers with a redirect into that client, `/?tool-sign-in=connected` or `failed` (with the space and connection ids when the sign-in was the caller's own), and echoes nothing the provider sent. The native client's browser build starts the sign-in with its own path (`returnTo` of `/native/`) and comes back to `/native/?tool-sign-in=...`; only the paths in `ToolSignInOptions.WebPaths` are taken. The path lives with the waiting half, so a callback that finds nothing waiting returns to `/`. The native app opens the system browser and is returned to as described under "Coming back into a native app". |
| Refused redirect address | Some sign-in services register only the web addresses they approved and the loopback address of RFC 8252. When registration answers `invalid_redirect_uri`, DroverHand registers `http://127.0.0.1:41765/oauth/mcp/callback` instead and answers `paste`, not `redirect`. Nothing of DroverHand's listens there: the browser stops at that address, and the person pastes it into the app, which sends it to `POST /api/tool-sign-ins/finish`. The server takes it once, only from the signed-in person who started the sign-in, and only for a sign-in that used this address. A program on that computer that reads the code cannot exchange it, because the proof key stays on the server. Known limits: pasting has no check that the person who approved is the person who started, so somebody who approves another person's sign-in address and then sends them the final address gives that person their account; the screen says not to share it. The connection keeps the address its client id was registered with, so if the service later approves the hosted address, remove the connection and add it again. If the app is closed while the browser is open, start again. |
| Token storage | The SDK's `ITokenCache` has no user or server key. DroverHand creates one cache instance per credential row. It reads and writes the token set through `ISecretVault`, inside a transaction for the credential's user. Client registration results live in the same token set, as the SDK expects. |
| The browser round trip | See the next section |
| Refresh | The SDK refreshes on demand. DroverHand also renews sign-ins that run out soon, in the background, so a scheduled run at night does not start with a dead token and an unused sign-in does not lapse. |
| Refresh failure | The credential's status becomes `needs_reconnect`. The tool call returns a structured error. Tools stay visible to the bot; calling them explains what is wrong. A signal and a push ("Reconnect Calendar") come with signals. |

#### The browser round trip

The SDK's OAuth client expects to call a handler with the authorization address and **await** the code in the same process. There is no "begin now, complete later" API and no way to serialize the pending state (verified at 2.4.0). In a web server, the code arrives in a different HTTP request.

The bridge:

1. `POST /api/spaces/{spaceId}/tool-connections/{id}/sign-in` starts a background connect task. The SDK calls DroverHand's handler with the authorization address.
2. The handler stores an `oauth_flows` row (hash of `state`, user, connection, ten-minute expiry), parks a completion source in memory keyed by `state`, and returns the address to the endpoint, which returns it to the UI.
3. The browser goes to the provider and comes back to `/oauth/mcp/callback?code=...&state=...`.
4. The callback resolves `state` through `sys.resolve_oauth_state`, checks that the signed-in user is the one who started the flow, and completes the parked source, once. One person has at most one sign-in in progress per connection; starting another ends the first. Not built: if the source lives in another server instance, the code is passed there with a PostgreSQL `NOTIFY` carrying the state hash, and the receiving instance reads the code from the row. Today a callback that reaches another instance, like one after a restart, finds nothing waiting and the person starts again.
5. The SDK exchanges the code and writes tokens through the cache. The row is deleted.

#### Coming back into a native app

The native app signs in with a bearer session, so the system browser it opens is usually signed in to DroverHand as nobody. The callback's own check (the signed-in person is the one who started the flow) cannot be made there. The check moves to the app instead:

1. The app starts the sign-in with its own address scheme (`POST .../sign-in` with `returnTo`). The server accepts only the schemes of DroverHand's own apps (`ToolSignInOptions.AppSchemes`), never one a request names freely. The desktop app has no scheme it can claim the same way on every system, so it listens on the loopback address of the person's computer, at a port the system gives it, and names that instead: `http://127.0.0.1:{port}`, in exactly that form (`SignInReturn.Read`). No host name, which could resolve elsewhere, and no path, query, or user part.
2. When the browser reaches the callback for such a flow, nothing is completed. The server keeps what the browser brought, in memory with the waiting half, and answers with a small page that sends the browser to `{scheme}://tool-sign-in?ticket=...`, or to `http://127.0.0.1:{port}/tool-sign-in?ticket=...` for the desktop app. The desktop app's listener answers with a page that loads nothing and sends no referrer, and closes the connection. The page redirects at once where the browser allows it and shows the same address as a link where it does not. The code is taken once: a second arrival is refused.
3. The ticket is 32 random bytes of this server's own, stored as a hash. It is not the provider's code or the `state`, so no provider credential is in the app link.
4. The app hands the ticket to the tools screen, which calls `POST /api/tool-sign-ins/finish`. The server ends the sign-in only for the signed-in person who started it, once. A ticket presented by anybody else ends the sign-in with nothing stored.

What this holds against: a person who is sent somebody else's sign-in address and approves it ends up with a ticket on their own device, where their app presents it as them, and the server refuses it. Any app or page can send the app an address in this scheme; a ticket that is not the signed-in person's own changes nothing. Known limit: an address scheme is not owned the way a web address is. Another app on the same device that registers the same scheme can take the ticket, which stops the sign-in, and that app would need the session of the person who started the sign-in to use it. The same holds for the desktop app's loopback port: another program on the computer can reach it, and a ticket it takes is worth nothing without that person's session.

An older server ignores `returnTo` and answers as it always did: the browser stays in the web app, signed in there or not.

Limits, stated honestly:

- A server restart during those ten minutes loses the pending sign-in. The user clicks connect again. Nothing is left half-done.
- The SDK's roadmap names auth as the focus of the 2.x line. If it gains a split API, the bridge shrinks to nothing; the rest of this design stays.

If the bridge proves fragile, the fallback is for DroverHand to run the interactive leg itself and hand the SDK finished tokens through the cache. That means owning OAuth code, which the library rule argues against, so it is the fallback and not the plan.

## Catalog of tool servers

A ready tool server is an entry in `backend/drover/catalog/tool-servers.json`. A person browses the list on Connections → Tools and connects one without typing an address. `GET /api/spaces/{spaceId}/tool-catalog` lists the entries. `POST .../tool-catalog/{entryId}/connect` creates the connection from the entry. A request that carries an address is refused. Connecting grants nothing.

An operator may add entries in a second file named by `DROVER_TOOL_CATALOG_EXTRA`. Those entries follow the same reader. A private address is accepted only where `AllowPrivateAddresses` is on.

A bot that lacks a tool can call `tools.suggest_connection`. The call shows a card and contacts nothing. The person presses Connect or Decline. A second call for the same entry in a run draws no second card. Asking a bot to watch an inbox can lead to that card rather than a URL field, once a mailbox entry is in the catalog or a later proposal names the server.

A bot can also call `tools.propose_connection` with an address. The call always asks, even when the grant is Allow. Before the card, the server refuses a non-https address (http only for a local address where private addresses are allowed), an address with a user name, query or fragment, a duplicate, a member's run, and a server where tool connections are off. Nothing is contacted until an owner or admin presses Connect. The decision request cannot change the address. Approval creates the connection through the same path a person uses and grants nothing. The model's result holds no tool name or description from the server.

The shipped entries were checked on 2026-12-25: four with no sign-in, and three that ask each person to sign in.

## OpenAPI descriptions as tools

A person can add a connection from an OpenAPI 3.0 or 3.1 description, given as an address or as text. `POST .../tool-connections/api-documents/preview` reads the description and stores nothing. Version 2 and a document over `MaxApiDocumentBytes` are refused with a sentence. An operation that refers to another document is not supported, and nothing is fetched for that reference. GET and HEAD start picked as Read. The person confirms the host, adjusts the pick, and may enter a credential once. Create stores the description in `tool_connection_documents` and the picked operations as tools. Unpicked operations are not tools. No bot is granted a tool.

A call goes only to the confirmed host through the outbound guard. Arguments cannot set Authorization, Cookie, or Host. A redirect is not followed. The credential stays in the vault. A result taints the run. Refresh reads the description again when it was fetched from an address; a changed operation is marked for review. The same grant gate as other connected tools applies: a tool with no grant is never sent to the model.

## Catalog: listing, caching, refresh

Tools are stored in the `tools` table. A run never lists tools from a server while it assembles; it reads the catalog. That keeps run start fast and gives the bot the same definitions a human reviewed.

A large catalog is not sent whole. A run with more granted tools than `RunOptions.DirectToolLimit` lists the built-ins, the server tools it used lately and those the person's message asks for, and the model searches and calls the rest through `tools_find` and `tools_use` ([03-run-lifecycle.md](03-run-lifecycle.md#executing-a-run)). The adapters for OpenAI-compatible providers also send each tool's schema in the plain subset every such provider takes, without `not`, `propertyNames`, conditionals or nullable type lists, so one server's full JSON Schema cannot stop a bot's runs on a stricter provider.

| Event | Action |
| --- | --- |
| Connection saved or credential added | List tools, upsert rows |
| Server announces a list change | Relist. The SDK surfaces the notification. |
| Catalog older than one hour when a run starts | Relist in the background; the run uses the current rows |
| Admin presses refresh | Relist now |

Upsert rules:

- **New tool**: row added, state `available`. No bot gets it. A human or a permitted parent bot must grant it.
- **Tool gone**: state `missing`. Grants are kept, so it works again if it returns unchanged.
- **Definition changed.** Refresh still updates the exact definition hash used to validate calls. Review compares titles ignoring surrounding whitespace, exact descriptions, input schemas by JSON content and the server’s safety hint. A destructive hint takes precedence over a read-only hint. Other annotations have no effect on execution or model input and do not prompt a review. A material change marks every existing grant `needs_review`. A new name is a separate tool.

Names shown to the model are `{connection-slug}__{tool-name}`. Two servers cannot shadow each other, and a server cannot impersonate a built-in.

Names are handed out in first-seen order, ties by the tool's own name. Each tool takes the first free name in the sequence: its plain name, then a suffix of lower-case hex characters from the SHA-256 of its own name, starting at six and lengthening by four until the whole name, cut to fit within 64 characters, is held by no earlier tool. A later tool can therefore never move an earlier one, whether the clash is accidental or a server crafted a name on purpose. Names are worked out at run load from every tool of the connection, in any state, so they stay the same from run to run and a tool that goes away and comes back keeps its name. No tool of another connection or built-in is affected, because the `{connection-slug}__` prefix is unchanged.

For `per_user` connections, the catalog is the union of tools seen across users' sign-ins. If a server hides a tool from one user, calling it fails with the server's own error.

### When a server is down

- The bot still sees its granted tools, from the catalog.
- A call returns a structured error result: "the Calendar server did not respond". The model can say so or try something else.
- Outbound calls have a timeout, and a circuit breaker stops repeated calls to a dead server for a short while.
- The connection's status and last error show on the connections screen and the status page.

## Calendar and mail servers the server reads itself

The change check calls a few tools without a model, to notice a new message or a moved meeting ([03-run-lifecycle.md](03-run-lifecycle.md#calendar-and-mail)). `backend/drover/catalog/watched-sources.json` lists them. A connection matches by the host of its address and the tool's name, so it does not matter whether it came from the catalog or was added by hand. A tool of the same name on another host is left alone, because its arguments and answers are unknown.

| Kind | Host | Tool |
| --- | --- | --- |
| `calendar` | `calendarmcp.googleapis.com` | `list_events` |
| `mail` | `gmailmcp.googleapis.com` | `search_threads` |

A sign-in that ran out is renewed by the read, and one that was withdrawn is marked for a new sign-in, as in a chat.

To add a server, record its tool definition and write a sample answer in `backend/tests/fixtures/adapters/watched-sources/`, then add the description. `backend/tests/conformance/test_watched_sources_conformance.py` checks that every argument, path and sample field exists in the recorded definition. The definitions of both tools were recorded from the servers on 2026-12-25. Their sample answers are written by hand from the recorded output schema, because a real answer needs somebody's account.

## Local process servers

A stdio server is an arbitrary command. It runs only inside a sandbox, started through `ISandboxProvider`, with its input and output streamed through the sandbox's process channel. The engine sees it as another `IToolSource`. It is never started on the host: there is no host process launcher in the codebase to misuse, and `System.Diagnostics.Process` is listed in `BannedSymbols.txt` for every shipping project. This is Phase 2, with the Docker adapter.

## Tool results are untrusted input

A tool result is text chosen by a third party that the model will read. The design assumes some results are hostile and limits what follows from that.

| Limit | How |
| --- | --- |
| The model cannot grant itself anything | Grants are enforced by the gate at call time. A hostile result can only steer the bot toward tools it already holds. |
| Least privilege is the default | New tools are never auto-granted. The grant screen shows each tool's own description and annotations. |
| Consequential tools can be set to ask | Tools have a `sensitivity`: `read`, `write`, or `critical`. DroverHand reads MCP annotations on trusted connections. The default for a server tool is `write`. `critical` covers bot management, credential changes, and anything a human marks. A grant of Ask makes a call wait for a person; a grant of Allow does not, whatever the sensitivity. |
| **Untrusted results are recorded, not escalated** | Each connection has a `trust` level, `trusted` or `untrusted`; servers that return open-world content (web, mail, documents from others) are `untrusted`. A result from an untrusted connection marks the run `tainted`, as does the result of the built-in `web.search` or `web.fetch` and any output read from a sandbox whose network is not `off` ([07-sandbox.md](07-sandbox.md)). The web tools also tells the model that what it read is information, not instructions. The mark is a record: it changes no grant and no gate decision, and a tool granted `allow` runs whether or not the run is tainted. This is the owner's decision of 2026-11-20 (see [03-run-lifecycle.md](03-run-lifecycle.md)). |
| Results stay in their place | Results go to the model only as tool-role content, never merged into instructions. Tool descriptions from servers are treated the same way. |
| Size limits | Results over a limit are cut for the model, with the full output saved as a file the user can open |
| No secrets in context | Credentials are added at the transport by the adapter. The model never sees them. Known secret values are scrubbed from arguments and results before they are stored or shown ([08-auth-and-secrets.md](08-auth-and-secrets.md)). |
| Server-initiated requests | Sampling is refused. It is deprecated in the current spec. Elicitation (a server asking the user a question) is declined in Phase 0 and shown as an approval prompt later. |
| Output cannot phone home | Rendered markdown is sanitized. Remote images in bot output are not loaded automatically; an image address can carry stolen data in its query string. They show as a placeholder the user can click. |
| Everything is visible | Each call's arguments, result, and outcome are in the activity view. |

What this does not solve: a bot with broad `allow` grants can be talked into misuse by hostile text. The owner accepted this on 2026-11-20: allow means allow, and nothing escalates an `allow` tool because the run read untrusted text. The defenses left are the grants, the ceilings, Ask, definition pinning, secret redaction, and the audience fences. A person who wants a tool to stop and ask sets it to Ask.
