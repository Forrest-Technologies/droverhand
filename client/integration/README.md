# Shared client integration smoke

This harness is the local check for [#1854](https://github.com/Forrest-Technologies/droverhand/issues/1854). It is not part of `npm test` or `npm run check`. Those stay offline and never start a server.

It starts its own resources, then drives the real `createApiTransport` against a disposable `Drover.Server`:

- a dedicated PostgreSQL container named for this run
- a loopback OpenAI-compatible sample model that returns `Sample 1854 reply`, offers `sample-1854-model` and `sample-1854-model-alt`, and fails the labeled prompt `Sample 1854 fail` until the smoke lets that retry succeed
- a first-run sample account labeled `Sample 1854`
- a sample bot labeled `Sample bot 1854`
- in-memory file saves labeled for this run

It does not use a real model provider, an existing account, or another worktree. Production registration of `createApiTransport` stays unchanged.

## Run

From the repository root, with Node 26, the .NET 11 SDK, and Docker:

```sh
dotnet build src/Drover.Server/Drover.Server.csproj -warnaserror
npm ci --prefix client --ignore-scripts --no-audit --no-fund
node client/integration/run.mjs
```

The script builds nothing itself. It expects the server project to be built already. It picks free loopback ports, writes keys and files under a private temporary directory, and removes only what it started.

## What it checks

Through `createApiTransport` in device mode:

1. Sign-in of the sample account
2. Session restore from the stored refresh token
3. Inbox, including after the main thread is opened
4. Opening the sample bot's main thread
5. History before and after a send
6. Send of `Sample 1854 hello`
7. The run event stream until the sample reply arrives
8. Replay of that same run from sequence 0
9. Search, reactions, and Markdown export of the sample conversation
10. Conversation model override to the alternate sample model, then clear back to the bot
11. Rewrite of the sample reply, then edit-and-resend of the sample hello
12. Create and edit a project, including bot scope, then create a thread in that project and move it
13. A labeled failed run, then retry until the sample reply arrives
14. Marking the thread seen
15. Sign-out, after which restore returns no session

Only initial setup and model connection provisioning use direct HTTP. Before opening chat, the shared transport lists connections, checks catalog and approval choices, creates a bot, edits its instructions and reloads it to verify the instructions, model and connection. Each mapped action is checked against the shape `createApiTransport` returns from the live server.

## Failures and cleanup

A failed assertion reports the step and expectation, then exits non-zero. The harness omits raw server logs, response bodies and observed strings because they can contain credentials. Cleanup uses the container ID returned by Docker.

Cleanup always runs: the server process, the sample model, the named PostgreSQL container, and the temporary directory. It does not stop other containers, other PostgreSQL instances, or a server already listening on 8080.

## Gaps this harness does not cover

- Browser-mode cookies and antiforgery as a page would send them
- Native device hosts, push, and live calls
- A second space, a second account, or tenant isolation
- Attachments, cancellation, and bot lifecycle actions such as pause or move
- Production wiring of `createApiTransport` into `index.js` (that stays until #1844)
- npm test and npm run check, which stay offline and never start this harness
