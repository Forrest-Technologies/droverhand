# Duo live simulator stack

This is the opt-in disposable stack for exercising the current React Apple host on a local simulator. It is not part of `npm test` or `npm run check`. Those stay offline and never start a server.

It starts its own resources from this worktree, seeds labeled sample data through `createApiTransport`, writes credentials to a private temporary `state.json`, and stays up until SIGINT or SIGTERM:

- a dedicated PostgreSQL container named for this run, published on loopback only, with its data in memory and the image digest `compose.yaml` pins
- the one-off `--initialize-database` step, which alone holds the superuser and owner passwords
- this worktree's Python API process and one worker process running one root run at a time, both signed in as `drover_app` and bound to a free loopback port
- a loopback OpenAI-compatible sample model with `sample-1854-duo-model` and `sample-1854-duo-alt`
- a first-run sample account labeled `Sample 1854 duo`
- a sample bot labeled `Sample bot 1854 duo`

It does not use a real model provider, an existing account, another worktree, production, or port 8080. It does not launch a simulator or a device. Production registration of `createApiTransport` stays unchanged.

## Run

From the repository root, with Node 26, uv, and Docker:

```sh
(cd backend && uv sync --locked)
node client/integration/duo-host.mjs
```

Or from `client/`:

```sh
npm run duo
```

It needs no client packages. The script installs nothing itself: it runs `backend/.venv/bin/python`, or the interpreter `DROVER_SMOKE_PYTHON` names, using the settings in `client/integration/python-server.mjs`. Docker pulls the PostgreSQL image if it is not there yet. It generates database, key, and account credentials for this run, writes private server keys under a `0700` directory with mode `0400`, writes `state.json` with mode `0600`, and prints the origin, state path, and labeled sample names. The server and worker receive only the settings this stack names, never the caller's environment. It does not print the password, setup code, or keys.

On the simulator, sign in with the origin and the email and password from `state.json`. Loopback HTTP is allowed for `127.0.0.1`.

## Failures and cleanup

A failed start reports the step and expectation, then exits non-zero. The harness omits raw server logs, response bodies and observed strings because they can contain credentials.

Cleanup always runs on startup failure, SIGINT, SIGTERM, and unexpected API or worker exit: the API and worker process groups, the sample model, the named PostgreSQL container (`docker rm -f -v`), and the temporary directory. It does not stop other containers, other PostgreSQL instances, a concurrent Duo stack, or a server already listening on 8080.

## Gaps this stack does not cover

- Launching, tapping, or recording a simulator or device
- Cover-display layout, keyboard overlap, or Send-button reachability
- Browser-mode cookies and antiforgery as a page would send them
- Production wiring of `createApiTransport` into `index.js` (that stays until #1844)
- npm test and npm run check, which stay offline and never start this stack
