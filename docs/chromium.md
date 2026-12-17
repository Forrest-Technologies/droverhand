# Connect a Chromium browser

DroverHand Browser lets a bot use ordinary web tabs in the browser profile where you install it. The browser connects directly to your own DroverHand server. It needs no desktop app, inbound port or native messaging host.

## Install the ZIP

Download `droverhand-chromium.zip` and `droverhand-chromium.zip.sha256` from the same [DroverHand release](https://github.com/Forrest-Technologies/droverhand/releases). Compare the SHA-256 digest before installing. On Linux run `sha256sum -c droverhand-chromium.zip.sha256`. On macOS run `shasum -a 256 -c droverhand-chromium.zip.sha256`.

- **Desktop Chromium 120 or later**. Extract the ZIP into a folder you will keep. Open the browser's extensions page, turn on Developer mode and choose **Load unpacked**. Select the folder containing `manifest.json`. Pin DroverHand Browser so you can always reach Pause.
- **Quetta for Android**. In a version that supports local extensions, open the extensions manager and use its ZIP import option. Select the original ZIP. See [Quetta's installation and troubleshooting guide](https://www.quetta.net/solutions/fix-browser-extension-not-working-quetta-android). Android can suspend background work. Open the browser again to let it reconnect.

## Pair and choose bots

1. Sign in to your trusted DroverHand server in your usual way. In the right space, open **Computers** and choose **Add a computer**. Copy the pairing command. The code works once for ten minutes.
2. Open **DroverHand Browser**, enter the server's HTTPS address and give this browser a distinct name. Paste the command or the last group of three four-character codes into **One-time code**. Choose **Connect browser** and review the browser's site permission prompt. The server address must match the command. Plain HTTP works only on loopback for local development.
3. Use **Choose bots in DroverHand** to allow all bots or just the bots you select for this browser. In each bot's tools, grant **Use my browser** (`local.browser`). Choose Ask for a server decision under the bot’s approval level or Allow to let the extension decide. New bots have no browser grant.
4. Start a private conversation with a chosen bot. Try asking it to open a public page in this browser and summarize the headings. With several browsers connected, name the one you want.
5. By default the extension asks once per bot and conversation. Look for the toolbar badge or notification, then choose **Allow this conversation** or **Don’t allow**. **Allow automatically** skips the browser prompt for eligible requests. Both modes respect server permissions. For fully automatic access in a private chat, the bot also needs Allow on its tool grant.

A bot sees the tabs it opens for this conversation and tabs you explicitly offer with **Share this tab**. A shared tab becomes available to the next approved bot that uses it. Only share a tab if you trust the eligible bots. Where the browser supports groups, new bot tabs join the existing group for that bot and conversation. You can keep working in another tab or window while the bot opens pages, reads, types, clicks and takes supported screenshots. An explicit activation or a private input handoff brings the controlled tab forward in its window.

A tab already in your own group keeps that group. Moving a managed tab out of the bot’s group revokes control of that tab. Moving an unrelated tab into the group does not grant access. Use **Share this tab** to offer it. If the browser restarts and clears session storage, share any existing tabs you still want the bot to use.

## If a bot cannot find the browser

**Connected** means the extension is talking to the server. **Choose bots** controls which bots may request this browser. It does not turn on a bot’s browser tool.

1. Open **Bots**, choose the bot that will do the work, then open **Tools → Your computers**. Set **Use my browser** to **Ask** or **Allow**. If the setting is unavailable, check the parent bot’s grant.
2. Check that **Computers → Choose bots** includes that bot or allows all bots. Keep the extension connected and resume access if paused.
3. Send a new message in a private chat in the same space. Ask the bot to list the connected browsers it can use. The bot can see eligible browser names before opening a tab. The bot’s sandbox has its own browser and cannot show which extensions are connected.
4. To use an existing page, select **Share this tab** in the extension and approve the request when prompted. An empty list of shared tabs does not mean the browser is disconnected.

## What the bot can do

The bot can open, activate, navigate, reload and close tabs, read text with element references, search within a page, move the visible pointer, click, drag, type, select options, send supported keys and scroll. It can read recent JavaScript console output and inspect the last 100 same-origin resource timings with `network`. These include request type, protocol, status when available, duration and sizes. Request URLs, headers, cookies and bodies are excluded from this diagnostic.

For passwords and other protected fields, the bot can request `handoff` with part of the field label. Check the site and field before typing directly in the browser. Choose **Continue** when finished or **Stop** to end control. Never send the value in chat.

With the debugger API it can also inspect accessibility information, follow history and send a screenshot to a model that sees images. The extension accepts named actions only. It has no arbitrary script or debugger command tool.

`type` replaces the contents of an editable text or number field using its reference from `read`. Use a decimal point for fractional numbers. Use `select` for a named option. The `key` action accepts Backspace, Ctrl+A as `["control", "a"]`, and arrow names such as `Down`, `ArrowDown` and `arrow_down`. Ctrl+digit sends a shortcut on browsers with debugger support. Enter numbers with `type`. Clipboard shortcuts remain blocked.

Version 1.0.6 supports [fast plans for a shared tab](architecture/25-screen-pilot.md#a-paired-chromium-tab).
When the space has Fast computer use enabled, the bot can queue routine actions and use the decision model
to choose the next action from the page and a permitted tab screenshot. Reload the updated extension to use it.

Version 1.0.5 looks for deeply nested controls, including menus and controls in open web components. A read waits briefly for late page content. Link destinations omit query strings and fragments. If a page changes, read again before using an old reference. If the browser reports an interrupted action, check what changed before repeating it. A page dialog may require your attention.

Screenshots, clicks, typing and scrolling need a page the browser can draw. When the device screen is off or the browser window is hidden, the extension refuses them without sending input. Reading, console and network still work. Wake the device or show the browser to use them again.

Some mobile browsers expose page scripting without the debugger. On those browsers the extension requests HTTP and HTTPS page access to work on shared pages, uses the page structure for reading and simulates input. Some sites require native input. Console capture starts when the page is instrumented. History inspection, tab-specific screenshots and some keys require the debugger. Tab groups depend on a separate browser API. The touch test simulates these missing APIs in desktop Chromium. It does not certify a particular Quetta version.

**Shared tabs use your signed-in web sessions.** A bot can submit forms and take actions as you. Page text, tab addresses, console messages and pictures may contain private information and can reach your model provider. Text results can remain in conversation history. The configured screen reader can answer a screenshot question for a text-only model. Otherwise the vision model sees the screenshot once. In a private conversation, open a screenshot step and choose **View screenshot** to fetch a recent image. Pinch, double-tap or use the zoom buttons, then pan or choose **Fit**. Previews are available in server memory for up to ten minutes and can disappear sooner after a restart or eviction. Pixels stay out of conversation history. Keep sensitive pages outside controlled tabs. Use a separate browser profile for narrower access. Incognito tabs, browser settings and the paired server origin are excluded.

## Stop, recover and update

- Use **Stop** on a controlled page, press Escape there or choose **Pause access** in the extension. Pause stops work locally even offline. Resume when ready.
- **Block access** forgets conversation approvals and tab assignments and returns the browser to Ask mode. **Disconnect browser** removes its local credential. If the server is unreachable, also remove the pairing under Computers when you reconnect.
- The browser retries lost polls, including after a server restart. It renews its own connector credential without your account password. Keep the server's Data Protection keys across deployments. If removed or offline past the refresh lifetime of 30 days, pair again. A stopped action is never automatically replayed.
- For an unpacked install, **Check for ZIP updates** opens repository releases. Verify the replacement, extract into the same folder and choose Reload on the extensions page. For ZIP import, follow the browser's replacement flow and pair again if the browser clears extension data. Unpacked installs have no silent repository updater. [Chromium distribution rules](https://developer.chrome.com/docs/extensions/how-to/distribute) provide separate store and managed distribution paths.

## Build and test

Run `node --test tests/Chromium/*.test.mjs` and `python3 scripts/package-chromium.py` from the repository root. The ZIP and checksum land in `artifacts/browser`. After a Release build, install Chromium using the Playwright CLI under `tests/Drover.Presentation.Tests/bin/Release/net11.0/.playwright/package`. Run `node tests/Chromium/browser.mjs` and `node tests/Chromium/mobile.mjs`. Set `DROVER_EXTENSION` to the extracted ZIP directory to test the distribution. Both checks run with temporary profiles and local fixtures.
