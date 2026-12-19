# Browser static web build

This is the opt-in static web build for the shared React `App` on the bridge-free browser transport from #1844. It is not part of `npm test` or `npm run check`, and it does not change native defaults or shipping workflows.

The live browser entry is `index.browser.js`. It mounts the shared `App` into a page root, keeps requests on the page origin, and uses the page file picker and download save.

## Static build

From the repository root, with Node 26 and the client packages installed:

```sh
npm ci --prefix client --ignore-scripts --no-audit --no-fund
npm run browser --prefix client
```

That writes `client/dist/browser/index.html`, `app.js`, and `manifest.json`. Pass `--out` after `node client/browser/build.mjs` to choose another directory.

The build installs the pinned scratch packages in [scratch/package-lock.json](scratch/package-lock.json): `react@19.3.0`, `react-dom@19.3.0`, and `react-native-web@0.21.2`. It checks those package licenses against `licenses/allowed.json` before bundling. The bundle uses the client's existing `react@19.3.0`. Metro runs with one worker. The scratch packages stay out of `client/package.json`.

Serve the output from the same origin as the API. The page expects `/app.js` and a `#root` element. A production host still has to send the server content security policy.

## Rendering proof

The Chromium rendering proof is a separate local check. It consumes this static build, serves it under the server content security policy, and drives a labeled sample sign-in and chat:

```sh
node client/browser/run.mjs
```

Playwright is loaded from `DROVER_PLAYWRIGHT`, a built `Drover.Presentation.Tests` output, or the restored `Microsoft.Playwright` 1.65.1 package. Chromium comes from `PLAYWRIGHT_CHROMIUM_EXECUTABLE` or the matching Playwright cache. The proof starts its own loopback sample server, generates its sample password and cookie values, and removes the temporary directory when it finishes.

## What the rendering proof checks

1. The Metro web bundle of `index.browser.js` does not include the managed gateway and does not use `eval`.
2. The page is served with the Python server’s default content security policy with no preview origin.
3. Sign-in shows accessible names `Email address`, `Password`, and `Sign in` at 1280 px and 360 px, in dark and light.
4. A rejected sample sign-in shows the error. Retrying with the keyboard as `Sample 1844` opens the sample bot chat.
5. Clicking Send and pressing Control+Enter each produce a labeled sample reply.
6. At 360 and 1280 px, both the email field and chat composer stay visible, their text color changes with the system color scheme, and the page fits horizontally.
7. With the viewport reduced to 360 × 375 px and to 360 × 240 px for a sign-in retry, the focused field and action stay visible. The check tests the button center before clicking can scroll it into view. It also checks the sample chat title for clipping.
8. Settings → Notifications reports that mobile push is unavailable on this host. Escape returns focus to the Notifications row.

The sample server is a labeled fixture for this proof. The reduced viewport checks layout only. A native keyboard still needs a device or simulator check.

## Gaps this work does not cover

- A production browser host, service worker, or Uno replacement
- Same-origin cookies against a real `Drover.Server`
- Live calls and push
- File picker and save against a real page, including a cancelled system dialog
- Sending a message in light mode
- Shipping `react-native-web` as a product dependency
- Serving the static files from `Drover.Server`
