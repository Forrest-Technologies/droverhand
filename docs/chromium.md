# Connect a Chromium browser

DroverHand Browser lets a bot use ordinary web tabs in the browser profile where you install it. The browser connects directly to your own DroverHand server. It needs no desktop app, inbound port or native messaging host.

## Install the ZIP

Download `droverhand-chromium.zip` and `droverhand-chromium.zip.sha256` from the [DroverHand companion release](https://github.com/Forrest-Technologies/droverhand/releases/tag/companion). Compare the SHA-256 digest before installing:

- Linux: `(cd artifacts/browser && sha256sum -c droverhand-chromium.zip.sha256)` for a locally built ZIP, or `sha256sum -c droverhand-chromium.zip.sha256` beside the downloaded files.
- macOS: `shasum -a 256 -c droverhand-chromium.zip.sha256`.
- Windows PowerShell: `(Get-FileHash .\droverhand-chromium.zip -Algorithm SHA256).Hash.ToLowerInvariant()` and compare it with the first 64 characters of the checksum file.

- **Desktop Chromium 120 or later (Chrome and Edge first)**. Extract the ZIP into a folder you will keep at the same path. Open the browser's extensions page, turn on Developer mode and choose **Load unpacked**. Select the folder containing `manifest.json`. Pin DroverHand Browser so you can always reach Pause.
- **Quetta for Android**. In a version that supports local extensions, open the extensions manager and use its ZIP import option. Select the original ZIP. See [Quetta's installation and troubleshooting guide](https://www.quetta.net/solutions/fix-browser-extension-not-working-quetta-android). Android can suspend background work. Open the browser again to let it reconnect.

The current package is version 1.0.11. It pairs a browser from a setup tab, so the site permission prompt no longer ends the first pairing, and keeps a request and its shared tabs through a short loss of the server. It pairs as the browser connector platform the Python server expects, scales fast-plan scroll steps by 100 CSS pixels per increment, accepts the key names the Python planner sends, and records a claimed job before acting so work interrupted by worker suspension or a browser restart fails closed instead of replaying input.

## Pair and choose bots

1. Sign in to your trusted DroverHand server in your usual way. In the right space, open **Computers** and choose **Add a computer**. Copy the pairing command. The code works once for ten minutes.
2. Open **DroverHand Browser** and choose **Open setup**. Setup opens in a tab, because the browser closes the small window when it asks for site permission. Paste the command into **Pairing command or one-time code**. That fills in the server address when it is empty. You can also paste only the last group of three four-character codes and enter the server's HTTPS address yourself. Give this browser a distinct name, choose **Connect browser** and review the browser's site permission prompt. The server address must match the command. Plain HTTP works only on loopback for local development.
3. Use **Choose bots in DroverHand** to allow all bots or just the bots you select for this browser. In each bot's tools, grant **Use my browser** (`local.browser`). Choose Ask for a server decision under the bot’s approval level or Allow to let the extension decide. New bots have no browser grant.
4. Start a private conversation with a chosen bot. Try asking it to open a public page in this browser and summarize the headings. With several browsers connected, name the one you want.
5. By default the extension asks once per bot and conversation. Look for the toolbar badge or notification, then choose **Allow this conversation** or **Don't allow**. A press on the notification opens the request, in a tab where the browser cannot open the small window. A request that ends before you answer leaves a sentence that it expired. Ask the bot to try again. **Allow automatically** skips the browser prompt for eligible requests. Both modes respect server permissions, Pause and Block. A job that is unattended (a routine) or from a shared conversation is refused.

A bot sees the tabs it opens for this conversation and tabs you explicitly offer with **Share this tab**. Sharing is consent for that tab only from the paired server origin; it does not grant the server or another origin access. A shared tab becomes available to the next approved bot that uses it, and a tab already controlled by a bot cannot be shared again until its access stops. Only share a tab if you trust the eligible bots. Where the browser supports groups, new bot tabs join the existing group for that bot and conversation. You can keep working in another tab or window while the bot opens pages, reads, types, clicks and takes supported screenshots. An explicit activation or a private input handoff brings the controlled tab forward in its window.

A tab already in your own group keeps that group. Moving a managed tab out of the bot's group revokes control of that tab. Moving an unrelated tab into the group does not grant access. Use **Share this tab** to offer it. If the browser restarts and clears session storage, share any existing tabs you still want the bot to use.

Restricted pages are never controlled. Browser settings and internal pages (`chrome://`, `edge://`, extension pages), the web store, incognito tabs, addresses with credentials in them, sensitive query or fragment token parameters, and the paired DroverHand server origin are refused. If a controlled tab navigates to one of those addresses, control of that tab is revoked and its debugger is detached before any further input. A tab that leaves its group while an action is running stops that action. An action that opens another page ends normally and answers with the new page. A fast plan goes on only on a page of the same site, and there only with a step that names a control or words on it. Once such a step has found what it named, keys and scrolling may follow. A step that uses an old reference or a point stops; read the page again before retrying. If you pause while an action's page is still being read, the bot is told that the action was done and gets no page.

## If a bot cannot find the browser

**Connected** means the extension is talking to the server. **Choose bots** controls which bots may request this browser. It does not turn on a bot’s browser tool.

1. Open **Bots**, choose the bot that will do the work, then open **Tools → Your computers**. Set **Use my browser** to **Ask** or **Allow**. If the setting is unavailable, check the parent bot’s grant.
2. Check that **Computers → Choose bots** includes that bot or allows all bots. Keep the extension connected and resume access if paused.
3. Send a new message in a private chat in the same space. Ask the bot to list the connected browsers it can use. The bot can see eligible browser names before opening a tab. The bot’s sandbox has its own browser and cannot show which extensions are connected.
4. To use an existing page, select **Share this tab** in the extension and approve the request when prompted. An empty list of shared tabs does not mean the browser is disconnected.

## What the bot can do

The bot can open, activate, navigate, reload and close tabs, read text with element references, search within a page, move the visible pointer, click, drag, type, select options, send supported keys and scroll. It can read recent JavaScript console output and inspect the last 100 same-origin resource timings with `network`. These include request type, protocol, status when available, duration and sizes. Request URLs, headers, cookies and bodies are excluded from this diagnostic.

For passwords and other protected fields, the bot can request `handoff` with part of the field label. Check the site and field before typing directly in the browser. Choose **Continue** when finished or **Stop** to end control. You have five minutes. Never send the value in chat. What the page wrote to its console before you chose **Continue** is left out of the bot's console output. After such a step, console output starts afresh each time you pause and resume. If the step ends without **Continue**, nothing more is recorded until another page opens in the tab.

With the debugger API it can also inspect accessibility information, follow history and send a screenshot to a model that sees images. The extension accepts named actions only. It has no arbitrary script or debugger command tool.

`type` replaces the contents of an editable text or number field using its reference from `read`. Use a decimal point for fractional numbers. Use `select` for a named option. The `key` action accepts Backspace, Ctrl+A as `["control", "a"]`, and names such as `esc`, `return`, `space`, `Down`, `ArrowDown` and `arrow_down`. Ctrl+digit sends a shortcut on browsers with debugger support. Enter numbers with `type`. Clipboard shortcuts remain blocked.

Version 1.0.9 supports [fast plans for a shared tab](architecture/25-screen-pilot.md#a-paired-chromium-tab). When the space has Fast computer use enabled, the bot can queue routine actions and use the decision model to choose the next action from the page and a permitted tab screenshot. Each pilot scroll increment moves 100 CSS pixels. Typed texts still come only from the plan, a commit step stays with the bot's model, and an interrupted batch stops before its next action. Reload the updated extension to use it.

An action answers as soon as the page has answered it. The extension watches the page and reads it once its first change has gone quiet. A page that shows no change is read after at most half a second, and a new page is waited for while it loads, up to ten seconds. When the bot asks for one action at a time, holds `local.browser` with Allow and no rule is set before or after a tool, the answer also carries the page as it is afterwards, so the bot goes on without a separate read. On a page used by its picture, such as a game or a map, a bot whose model reads pictures gets the next picture with it, unless a password or another protected field on the page is filled in, or the view shows an embedded frame, whose fields the extension does not check. The bot can still ask for a screenshot. Pictures are sent as JPEG. The pointer glides to the control while the click is sent. With reduced motion it is placed there at once.

Version 1.0.5 looks for deeply nested controls, including menus and controls in open web components. A read waits briefly for late page content. Link destinations omit query strings and fragments. If a page changes, read again before using an old reference. If the browser reports an interrupted action, check what changed before repeating it. A page dialog may require your attention.

Screenshots, clicks, typing and scrolling need a page the browser can draw. When the device screen is off or the browser window is hidden, the extension refuses them without sending input. Reading, console and network still work. Wake the device or show the browser to use them again.

Some mobile browsers expose page scripting without the debugger. On those browsers the extension requests HTTP and HTTPS page access to work on shared pages, uses the page structure for reading and simulates input. Some sites require native input. Console capture starts when the page is instrumented. History inspection, tab-specific screenshots and some keys require the debugger. Tab groups depend on a separate browser API. The touch test simulates these missing APIs in desktop Chromium. It does not certify a particular Quetta version.

**Shared tabs use your signed-in web sessions.** A bot can submit forms and take actions as you. Page text, tab addresses, console messages and pictures may contain private information and can reach your model provider. Text results can remain in conversation history. A paired browser screenshot is available when the bot's own model has vision and the bot has no separate screen reader selected. The model sees the screenshot once. In other configurations, use the browser's text and element reads. The separate screen reader handles picture requests on paired desktops and phones. In a private conversation, open a screenshot step and choose **View screenshot** to fetch a recent image. Pinch, double-tap or use the zoom buttons, then pan or choose **Fit**. Previews are available in server memory for up to ten minutes and can disappear sooner after a restart or eviction. Pixels stay out of conversation history. Keep sensitive pages outside controlled tabs. Use a separate browser profile for narrower access. Incognito tabs, browser settings and the paired server origin are excluded.

### What you see while it works

The bot's pointer moves to each place it uses, with a few words beside it, such as "Sample scout: Click Export". With the `show` action the bot can also draw circles, boxes, arrows and labels on a page to point something out. The words go after a few seconds, and the pointer rests where it was as long as the bot controls the tab. Marks click nothing, cannot be put on a password or other sensitive field, cannot be put on an embedded page by a point, follow the element they belong to, and go after at most 60 seconds.

Your conversation shows a small picture of the tab after each step, also when the tab is in the background. Only you can load it, and the bot never gets it. When a step opens another page, the picture shows that page. No picture is sent of a page with a password field, a protected field or a visible embedded frame, or in a browser without the debugger. The words in the conversation still say what the bot did.

## Stop, recover and update

- Use **Stop** on a controlled page, press Escape there or choose **Pause access** in the extension. An Escape that the bot sends to the page does not pause access. Pause stops work locally even offline, withdraws `browserEnabled` state from the server and releases attached tabs. Resume when ready.
- **Block access** forgets conversation approvals and tab assignments and returns the browser to Ask mode. **Disconnect browser** removes its local credential. If the server is unreachable, also remove the pairing under Computers when you reconnect.
- If you take away the extension's access to your server in the browser's settings, the extension says **Needs access**. Choose **Allow access**, or give the access back in the browser's settings. It reconnects by itself.
- The browser retries lost polls, including after a server restart. A request that is waiting or running goes on when the server answers again within 45 seconds. It renews its own connector credential without your account password. The server rotates the refresh credential: the extension saves the replacement before using the new access token, the previous refresh token may retry only until the new access token is used, and reuse after that or removal revokes the credential and requires pairing again. Keep the server's Data Protection keys across deployments. If removed or offline past the refresh lifetime of 30 days, pair again.
- A job is recorded on the extension before any page action. If the service worker is suspended, the browser restarts, or the reply is lost, a later claim of that same job is refused with an error instead of repeating input. Read the page before asking again. A stopped action is never automatically replayed. The extension forgets these records after a day.

### Update and roll back an unpacked ZIP

An unpacked extension's identity and local storage belong to the folder path you selected. Keep that path unchanged when updating or rolling back so the browser keeps the pairing, approvals and pause state.

1. Pause access in the extension. Download the new release's `droverhand-chromium.zip` and `droverhand-chromium.zip.sha256` together and verify the digest as above. Keep the previous ZIP, checksum and a copy of the old files for rollback.
2. Extract the new ZIP to a temporary folder and confirm it contains `manifest.json` with the expected version. Replace the files in the original extension folder with the new files, without changing that folder's path or name. Open the extensions page and choose **Reload** for DroverHand Browser. Check the footer shows the expected version, then resume access.
3. To roll back, verify the previous ZIP and checksum, extract it to a temporary folder, replace the files in the same original extension folder with the previous version's files, and choose **Reload** again. The connector stays paired because the path and extension data did not change. Confirm the version in the footer and test **Share this tab** or a read before resuming routine work.

**Check for ZIP updates** opens the fixed companion release. Unpacked installs have no silent repository updater. For ZIP import (including Quetta), follow the browser's replacement flow; if the browser clears extension data, pair again. To roll back a ZIP import, import the previous verified ZIP and pair again if needed. [Chromium distribution rules](https://developer.chrome.com/docs/extensions/how-to/distribute) provide separate store and managed distribution paths.

## Build and test

From the repository root:

```sh
node --test tests/Chromium/*.test.mjs
python scripts/package-chromium.py
```

The verified ZIP and checksum land in `artifacts/browser/droverhand-chromium.zip` and `artifacts/browser/droverhand-chromium.zip.sha256`. The package test checks the checksum, reproducible contents, manifest entry points, icons and runtime file list. The unit tests cover the Python rotating refresh rules, restricted tabs and consent, Stop and interruption, replay refusal, fast-plan wire shapes and scroll scaling.

For real-browser smoke checks, a full Chromium binary and Playwright are needed (headless shell alone does not load extensions). Set `DROVER_PLAYWRIGHT` to a Playwright `index.mjs` and `PLAYWRIGHT_CHROMIUM_EXECUTABLE` to the Chromium executable, then run:

```sh
node tests/Chromium/browser.mjs
node tests/Chromium/mobile.mjs
```

The browser check pairs against a local fixture that enforces the Python server's browser platform and state restrictions, exercises grouping, reads and forms, handoff, Stop, Escape, Pause, Block, dropped claims, worker and browser restart and disconnect. Set `DROVER_EXTENSION` to an extracted ZIP directory to test the built distribution. Both checks use temporary profiles and local fixtures only.
