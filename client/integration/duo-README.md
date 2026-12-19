# Duo live simulator stack

This is the opt-in disposable stack for exercising the current React Apple host on a local simulator. It is not part of `npm test` or `npm run check`. Those stay offline and never start a server.

It starts its own resources from this worktree, seeds labeled sample data, writes credentials to a private temporary `state.json`, and stays up until SIGINT or SIGTERM:

- a dedicated PostgreSQL container named for this run
- a loopback OpenAI-compatible sample model with `sample-1854-duo-model` and `sample-1854-duo-alt`
- this worktree's already-built `Drover.Server`, bound to a free loopback port
- a first-run sample account labeled `Sample 1854 duo`
- a sample bot labeled `Sample bot 1854 duo`

It does not use a real model provider, an existing account, another worktree, production, or port 8080. It does not launch a simulator or a device. Production registration of `createApiTransport` stays unchanged.

## Run

From the repository root, with Node 26, the .NET 11 SDK, and Docker:

```sh
dotnet build src/Drover.Server/Drover.Server.csproj -warnaserror
npm ci --prefix client --ignore-scripts --no-audit --no-fund
node client/integration/duo-host.mjs
```

Or from `client/`:

```sh
npm run duo
```

The script builds nothing itself. It expects the server project to be built already. It generates database and account credentials for this run, writes them only to `state.json` with mode `0600`, and prints the origin, state path, and labeled sample names. It does not print the password, setup code, or keys.

On the simulator, sign in with the origin and the email and password from `state.json`. Loopback HTTP is allowed for `127.0.0.1`.

## Failures and cleanup

A failed start reports the step and expectation, then exits non-zero. The harness omits raw server logs, response bodies and observed strings because they can contain credentials.

Cleanup always runs on startup failure, SIGINT, SIGTERM, and unexpected server exit: the server process group, the sample model, the named PostgreSQL container, and the temporary directory. It does not stop other containers, other PostgreSQL instances, a concurrent Duo stack, or a server already listening on 8080.

## Gaps this stack does not cover

- Launching, tapping, or recording a simulator or device
- Cover-display layout, keyboard overlap, or Send-button reachability
- Browser-mode cookies and antiforgery as a page would send them
- Production wiring of `createApiTransport` into `index.js` (that stays until #1844)
- npm test and npm run check, which stay offline and never start this stack
