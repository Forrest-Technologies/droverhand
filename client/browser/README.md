# Browser rendering proof

This is a local check for the shared React `App` on the bridge-free browser transport from #1844. It is not part of `npm test` or `npm run check`, and it does not change native defaults or shipping workflows.

The candidate at `15336c79` registered the browser entry and tested transport. Registration alone does not draw. This proof mounts that same `App` into a page root, serves it under the server content security policy, and drives a labeled sample sign-in and chat in Chromium.

## Run

From the repository root, with Node 26, the client packages installed, and the Playwright Chromium already used by the native browser checks:

```sh
npm ci --prefix client --ignore-scripts --no-audit --no-fund
node client/browser/run.mjs
```

The script installs `react-native-web@0.21.2` and `react-dom@19.3.0` into a temporary directory after checking those packages and their dependencies against `licenses/allowed.json`. The bundle uses the client's existing `react@19.3.0`. It does not add them to `client/package.json`. It starts its own loopback sample server, uses a generated sample password, and removes the temporary directory when it finishes.

Playwright is loaded from `DROVER_PLAYWRIGHT`, a built `Drover.Presentation.Tests` output, or the restored `Microsoft.Playwright` 1.65.1 package. Chromium comes from `PLAYWRIGHT_CHROMIUM_EXECUTABLE` or the matching Playwright cache.

## What it checks

1. The Metro web bundle of `index.browser.js` does not include the managed gateway and does not use `eval`.
2. The page is served with the current `SecurityHeaders` policy.
3. Sign-in shows accessible names `Email address`, `Password`, and `Sign in` at 1280 px and 360 px, in dark and light.
4. Keyboard entry of the labeled sample account `Sample 1844` opens the sample bot chat.
5. Sending `Sample 1844 hello` shows the labeled sample reply.

The sample server is a labeled fixture for this proof. It is not a second product API.

## Integrate with `15336c79`

Keep the native default and rollback changes from `15336c79`. Take these browser files from that commit if they are missing:

- `client/index.browser.js`
- `client/src/bridge.web.ts`
- `client/src/browserAntiforgery.ts`
- `client/src/browserFetch.ts`
- `client/src/browserFiles.ts`
- `client/src/browserLiveEntry.ts`
- `client/tests/browserLiveEntry.test.mjs`

Then take the mount in `index.browser.js` and this proof from the browser-render branch. Do not copy native bundle defaults from this branch.

## Gaps this proof does not cover

- A production browser host, service worker, or Uno replacement
- Same-origin cookies against a real `Drover.Server`
- File pickers, live calls, push, and keyboard-only chat send
- Chat in light mode
- Shipping `react-native-web` as a product dependency
