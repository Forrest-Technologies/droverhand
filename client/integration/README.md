# Shared client integration smoke

This harness is the local check for [#1854](https://github.com/Forrest-Technologies/droverhand/issues/1854). It is not part of `npm test` or `npm run check`. Those stay offline and never start a server.

It starts its own resources, then drives the real `createApiTransport` against a disposable Python server:

- a dedicated PostgreSQL container named for this run, published on loopback only, with its data in memory and the image digest `compose.yaml` pins
- the one-off `--initialize-database` step, which alone holds the superuser and owner passwords
- the API process and one worker process running one root run at a time, both signed in as `drover_app`
- a loopback OpenAI-compatible sample model that returns `Sample 1854 reply`, offers `sample-1854-model` and `sample-1854-model-alt`, and fails the labeled prompt `Sample 1854 fail` until the smoke lets that retry succeed
- a first-run sample account labeled `Sample 1854`
- a sample bot labeled `Sample bot 1854`
- in-memory file saves labeled for this run

It does not use a real model provider, an existing account, or another worktree. Production registration of `createApiTransport` stays unchanged.

## Run

From the repository root, with Node 26, uv, and Docker:

```sh
(cd backend && uv sync --locked)
node client/integration/run.mjs
```

It needs no client packages. The script installs nothing itself: it runs `backend/.venv/bin/python`, or the interpreter `DROVER_SMOKE_PYTHON` names. Docker pulls the PostgreSQL image if it is not there yet. The script generates every password and key, picks free loopback ports, writes keys, files and logs under a private temporary directory, and removes only what it started. The server processes get only the settings the smoke names, never the caller's environment.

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

A failed assertion reports the step and expectation, then exits non-zero. The harness omits raw server logs, response bodies and observed strings because they can contain credentials. Cleanup removes the container by the random name this run gave it.

Cleanup runs after a pass, a failure, Ctrl-C, or SIGTERM: the server and worker processes, the sample model, the named PostgreSQL container, and the temporary directory. It does not stop other containers, other PostgreSQL instances, or a server already listening on 8080.

## Gaps this harness does not cover

- The Duo host ([duo-README.md](duo-README.md)) and `android-live.mjs`, which still start the retired .NET server
- Browser-mode cookies and antiforgery as a page would send them
- Native device hosts, push, and live calls
- A second space, a second account, or tenant isolation
- Attachments, cancellation, and bot lifecycle actions such as pause or move
- Sentence-rule drafting, judged dry-runs, enabling a schedule, run-once, and incoming-call routines
- Device and browser host verification before maintainers retire the rollback `index.js` entry
- npm test and npm run check, which stay offline and never start this harness
