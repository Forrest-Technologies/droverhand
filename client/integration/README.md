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
4. Manual sample rule creation, dry-run, update, toggle, removal, and safe refusals
5. Disabled sample schedule creation, time-zone update, listing, removal, and safe refusals
6. Opening the sample bot's main thread
7. History before and after a send
8. Send of `Sample 1854 hello`
9. The run event stream until the sample reply arrives
10. Replay of that same run from sequence 0
11. Search, reactions, and Markdown export of the sample conversation
12. Conversation model override to the alternate sample model, then clear back to the bot
13. Rewrite of the sample reply, then edit-and-resend of the sample hello
14. Create and edit a project, including bot scope, then create a thread in that project and move it
15. A labeled failed run, then retry until the sample reply arrives
16. Marking the thread seen
17. Sign-out, after which restore returns no session

Only initial setup and model connection provisioning use direct HTTP. Before opening chat, the shared transport lists connections, checks catalog and approval choices, creates a bot, edits its instructions and reloads it to verify the instructions, model and connection. It then authors a sample rule and a disabled time routine through the same request shapes the Crew editor sends: manual rule creation, dry-run, update, toggle, removal, disabled schedule creation, a time-zone update, listing, removal, and safe refusals. Each mapped action is checked against the shape `createApiTransport` returns from the live server. The schedule stays off. The smoke does not draft a sentence, run a routine, or call a live provider.

## Failures and cleanup

A failed assertion reports the step and expectation, then exits non-zero. The harness omits raw server logs, response bodies and observed strings because they can contain credentials. Cleanup uses the container ID returned by Docker.

Cleanup always runs: the server process, the sample model, the named PostgreSQL container, and the temporary directory. It does not stop other containers, other PostgreSQL instances, or a server already listening on 8080.

## Gaps this harness does not cover

- Browser-mode cookies and antiforgery as a page would send them
- Native device hosts, push, and live calls
- A second space, a second account, or tenant isolation
- Attachments, cancellation, and bot lifecycle actions such as pause or move
- Sentence-rule drafting, judged dry-runs, enabling a schedule, run-once, and incoming-call routines
- Device and browser host verification before maintainers retire the rollback `index.js` entry
- npm test and npm run check, which stay offline and never start this harness
