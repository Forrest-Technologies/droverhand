# Browser rendering proof

This is a local check for the shared React `App` on the bridge-free browser transport from #1844. It is not part of `npm test` or `npm run check`, and it does not change native defaults or shipping workflows.

The candidate at `15336c79` registered the browser entry and tested transport. Registration alone does not draw. This proof mounts that same `App` into a page root, serves it under the server content security policy, and drives a labeled sample sign-in and chat in Chromium.

## Run

From the repository root, with Node 26, the client packages installed, and the Playwright Chromium already used by the native browser checks:

```sh
npm ci --prefix client --ignore-scripts --no-audit --no-fund
node client/browser/run.mjs
```

The script installs `react-native-web@0.21.2` and `react-dom@19.3.0` into a temporary directory and checks their package licenses against `licenses/allowed.json` before bundling. The bundle uses the client's existing `react@19.3.0`. It does not add them to `client/package.json`. It starts its own loopback sample server, generates its sample password and cookie values, and removes the temporary directory when it finishes.

Playwright is loaded from `DROVER_PLAYWRIGHT`, a built `Drover.Presentation.Tests` output, or the restored `Microsoft.Playwright` 1.65.1 package. Chromium comes from `PLAYWRIGHT_CHROMIUM_EXECUTABLE` or the matching Playwright cache.

## What it checks

1. The Metro web bundle of `index.browser.js` does not include the managed gateway and does not use `eval`.
2. The page is served with the current `SecurityHeaders` policy.
3. Sign-in shows accessible names `Email address`, `Password`, and `Sign in` at 1280 px and 360 px, in dark and light.
4. A rejected sample sign-in shows the error. Retrying with the keyboard as `Sample 1844` opens the sample bot chat.
5. Clicking Send and pressing Control+Enter each produce a labeled sample reply.
6. At 360 and 1280 px, both the email field and chat composer stay visible, their text color changes with the system color scheme, and the page fits horizontally.
7. With the viewport reduced to 360 × 375 px and to 360 × 240 px for a sign-in retry, the focused field and action stay visible. The check tests the button center before clicking can scroll it into view. It also checks the sample chat title for clipping.
8. Settings → Notifications reports that mobile push is unavailable on this host. Escape returns focus to the Notifications row.

The sample server is a labeled fixture for this proof. The reduced viewport checks layout only. A native keyboard still needs a device or simulator check.

## Gaps this proof does not cover

- A production browser host, service worker, or Uno replacement
- Same-origin cookies against a real `Drover.Server`
- File pickers, live calls, and push
- Sending a message in light mode
- Shipping `react-native-web` as a product dependency
