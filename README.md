<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brandkit/01-logos/svg/horizontal-dark.svg" />
    <img src="assets/brandkit/01-logos/svg/horizontal-light.svg" width="430" alt="DroverHand" />
  </picture>
</h1>

<p align="center"><strong>A crew of AI bots you run on your own server.</strong></p>

<p align="center">
  <a href="https://github.com/Forrest-Technologies/droverhand/actions/workflows/ci.yml"><img src="https://github.com/Forrest-Technologies/droverhand/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status on main" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache%202.0-blue" alt="License: Apache 2.0" /></a>
  <a href="https://plan.forresttech.net/share/view/c0cf8abb-fcb5-4228-9d61-55648dacb731"><img src="https://img.shields.io/badge/roadmap-public%20board-blue" alt="Public roadmap board" /></a>
  <a href="https://github.com/Forrest-Technologies/droverhand/releases"><img src="https://img.shields.io/github/v/release/Forrest-Technologies/droverhand?include_prereleases&label=android%20preview" alt="Latest Android preview release" /></a>
</p>

> [!NOTE]
> DroverHand was formerly called Drover. Existing installations keep their database, configuration, keys, and app identifiers when upgrading.

> DroverHand is still in early development. Screens change often, and some features are incomplete. Bug reports and fixes are welcome. See [Contributing](#contributing).

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#screenshots">Screenshots</a> ·
  <a href="#features">Features</a> ·
  <a href="#security">Security</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#roadmap">Roadmap</a> ·
  <a href="docs/self-hosting.md">Self-hosting guide</a>
</p>

Start with one bot. Choose its model, tell it what to do, and give it the tools it needs. Ask it a question in **Chats**. In **Crew**, you can add bots that report to it and decide which tasks it can hand off.

The Python server runs each job and checks permissions whenever a bot calls a tool. You can close the app, return on another device, and pick up the conversation.

## The idea

We wanted an assistant we could change. When you host DroverHand, you choose which tools to connect, how long to keep your data, and what your bots can do. The source is available under Apache 2.0.

DroverHand protects each person's data and encrypts stored credentials. Private network access is open by default so models on your network work out of the box. You can restrict that access in the server settings. The server connects to providers through [adapters](docs/architecture/01-solution-layout.md).

## Features

See the [roadmap](#roadmap) for planned work. The [capabilities page](docs/capabilities.md) links each area to its open issues.

### Bots

Choose **Chat** beside a bot in **Crew** to open its main conversation. A bot can hand work to a bot below it and wait for an answer. When the handoff ends, its asking bot, task, outcome, and bounded answer are kept as one compact note in the target bot's main conversation for the same person. That bot can use the note as quoted context in a later run, and the note reaches the memory provider with the next completed run in that chat. A client that does not know the part shows the note's plain text instead of an empty row. The asking card can open the target chat at the note, and both cards open the full handoff conversation. People who cannot read the asking conversation cannot read its note. Posting, editing, regenerating, switching versions, and retrying are disabled in the handoff conversation itself.

The message API also accepts structured bot mentions. Mentioning another bot asks that bot to answer with recent conversation context, using its own grants. The person must be able to start a conversation with that bot; mentioning it gives neither bot more access. Its answer appears through the existing handoff card, and its own main conversation receives a handoff note. The original bot reads the answer as quoted reference data on its next turn. Composer suggestions and mention chips follow separately in #1237.

If you grant the crew tools, a bot can list, create, edit, and remove bots below it, including picking any usable model and connection in the space and granting tools within its own effective grants. Creating a bot or granting gated tools always waits for a person's approval.

Each run has a token cap. The hosted preset also limits a run to 50 model calls. Without a model-call limit, the run still stops after 200 calls that report no token use. Self-hosted operators can raise or remove that safeguard. Handoffs stop at five levels or when they reach their cost budget. The hosted preset caps a delegation tree at 50 runs. On your own server, you can raise these defaults. If a run or handoff hits a limit, the conversation card names the limit and shows the usage and cap. Editors can open that bot's Limits settings from the card.

Each bot gets a character drawn from a set of parts (head, visor, top, mark, tilt, and color), a square picture
uploaded from the bot editor, or an animated head. A space with an image model can draw picture options from a
description, and the server can make the animated head from a picture or a description while you do something else. The visor, picture ring or animation shows whether the bot is thinking, writing, running a
tool, waiting, idle, or failed. The same state shows in words for screen readers and for anyone who turns motion
off.

### Conversations

Replies stream into the conversation. Each turn lists what the bot did. Open a row to see a tool call's arguments, output, and result. When you answer an approval request, focus moves to that card without scrolling away from the other requests. When you say something DroverHand can keep as a rule, a card under your message asks. Yes adds it and No leaves it out. The card then becomes one line, Rule added or Rule not added, which you can open. Answering keeps your scroll position and moves focus to that line. An answer to a bot card keeps the card's question above your message, including after a reload. You can edit a message, regenerate a reply, open a side chat, or read the running summary.

Choose **Reply** from a message menu to quote it. The quote links back to the original message and gives the bot context. A bot with the `conversation.show` grant can also display a [card](docs/ux/agent-cards.md) in the conversation. Select an answer on the card to send it.

Open **Settings → Appearance** to compare ten themes in dark, light, or black mode. Front Office is the default. Try Paper Ledger for long reads, Workbench for larger text, or Quiet Hours for muted colors. Night Yard, Signal Room, Blueprint, and Foundry offer different takes on a technical workspace. Candy Circuit has bright pastels and Green Screen has terminal-style headings. Your theme, mode, and accent sync across devices when you sign in. Offline changes sync when the server is reachable.

**Background on this device** follows the theme unless you pick a plain surface, dots, a grid, or ruled lines. Dots and grids also have a gentle fade option. With reduced motion enabled, the pattern stays still.

Code, tables, diffs, logs, and binary data have their own display formats. You can wrap lines and open blocks full screen. Blocks over 400 lines or 64 KiB show a preview until you ask for the rest.

Search your conversations or export one as Markdown or JSON. Drop files anywhere in a conversation or paste a picture into it. DroverHand extracts text from PDF and office documents for the model. Large pictures get a static preview up to 480 pixels on the longest side. Download saves the original. A drop accepts the first 100 files, and pasted pictures are limited to 64 MiB and 32 million pixels. If an attachment is rejected, DroverHand tells you why.

Use projects to group conversations around shared files. When you configure a separate preview domain, HTML the bot writes opens there, away from your session cookies.

Open **Settings → Shared instructions** to write instructions once for every bot. Owners and admins add named blocks for the space, put them in order, and turn each one on or off; members can read them. Each person picks a style (Brief, Plain language, or Step by step to start from, then edit it), and every bot that answers them writes in it, in every space. A bot reads its own instructions first, then its project's, then the space's, then your style. A bot can be set to ignore the space's blocks in the bot editor, and its activity names the blocks it was given. None of it changes a tool, rule, or limit.

If a conversation fails to load, choose **Try again**. The message field stays disabled until the conversation loads. Screen readers can read the reason while the field is disabled.

Sometimes a model replies with raw tool-call markup. DroverHand shows an unusable tool request in the conversation or handoff answer without running a command, even when the markup ends mid-request. Expand the original reply to inspect or copy it. It stays available in exports and activity. Choose **Try again** when the reply can be regenerated.

A bot's Look section can generate picture options through an existing image-capable connection. It chooses a model
from the bot's connection first, then the lowest known price, then catalog order. Tap the quiet **Made with** line
to choose another image model in place. If none is available, provider links open **Add connection** with that
provider selected. Key-based OpenAI, Google Gemini, Venice, and compatible image endpoints are supported; plan
sign-in does not provide image generation.

### Tools

You can connect an MCP server without authentication or use a header or sign-in. DroverHand encrypts stored headers. If a server changes a tool's definition, DroverHand marks that tool's grants for review.

Built-in tools include time, web page reading, memory notes, a private game plan, handoffs, crew management, and
outbound phone calls. Web search uses the search service you configure. Image creation uses an image-capable model from any connection in the space.

Compose builds a local sandbox image. In **Crew**, choose **Sandbox** beside the bot to set up its computer. See the [sandbox guide](docs/self-hosting.md#sandboxes) for provider options and network limits. A bot with a sandbox can run commands, read and write files, and send files back to you.

If the sandbox has a screen, the bot can use it and hand it over when you need to act, such as signing in. For one value in one field, the bot asks in a secure card instead: the value goes straight to the sandbox screen and never enters the conversation or the bot's model context. You can click or drag with a mouse or touch, long-press to right-click, and scroll with two fingers. Held buttons release after 10 seconds idle or 60 seconds total. The screen queues up to eight waiting touches and limits input per person and space.

A secure card keeps the run and shared screen waiting until its submission finishes. If the server stops after the value may have been typed, recovery reports that typing was not confirmed and never types the value again.

Open a bot's sandbox page to watch its screen, use its terminal, pause or resume it, rebuild it, or turn it off. Uploads need a writable directory. If the destination is unavailable, DroverHand returns HTTP 503 with `storage_unavailable` and asks you to contact the server administrator. When upgrading, check that `Files__Path` points to the persistent upload volume.

### Models and cost

Use the built-in hosted provider, or any server that speaks the chat completions API, including one on your own network. You can pick a named provider, paste a key, or sign in where the provider offers it. You can set fallback models for a whole space or for one bot. Streamed replies keep their final token totals, including on Anthropic connections. The Usage screen shows cost per run and per bot.

### Memory, routines, rules, and extensions

- **Memory.** A bot keeps notes per person. You can read, search, edit, remove, restore, and save them from the conversation, write notes once for all of your bots, and bring notes in from a text or a file after a review. On your own server, bots also learn from private conversations through [Mem0](docs/self-hosting.md#memory-service) and recall facts in later chats, each with the day it was learned. Your lead can recall what your other bots learned, except the ones you keep private.
- **Why did my lead bring this up?** Choose **Why this?** on a message to see the reason and any items behind it. Open **Initiative** from the bot menu or the bot’s page. **What your lead is keeping track of** lists open items, their sources and the next check. Edit an item, mark it done or dismiss it there. **On its own** shows recent checks, costs and overnight changes. Turn on **Quiet decisions only** to see why your lead stayed quiet. In a private main chat, try “stop telling me about parking”, “less of this” or “only in the morning”. You’ll see what would change before you choose whether to save it.
- **Initiative.** One bot at a time thinks ahead for a person in a space: their lead. The first bot they write to takes the role and says so once, with buttons for its settings and to turn it off. Quiet hours and an 08:00 weekday brief start in the device's own time zone without opening settings. They can move the role to another, and it moves by itself when the lead is paused, removed or no longer allowed. The person's bots share one private game plan, which belongs to the person, so removing a bot loses nothing. Each of those bots is given what is open for the person, with the name of the bot that noticed it. The person can keep any bot except the lead private on its Memory page, and it then adds and reads nothing. The person chooses whether the lead stays off, suggests, drafts, or acts within its existing grants, what it may read, quiet hours, a brief time, and a daily limit on what their bots do on their own: $5 by default, another amount, a number of tokens, or no limit. Chat and routines are not counted. Today's use stays visible and matches Usage. A call without a price counts as nothing through a personal plan or the person's own server; any other one uses up a cost limit, and the page says so. The person can read, add, change, and remove every plan entry on the bot's page. The lead thinks ahead for the person on its own, started by a change or by their brief time and never by a blind timer: a check in code, with no model call, notes what happened (new messages in their conversations with any of their bots, a run that failed, a request nobody answered, an accepted signed call, a change in a read tool they marked, a new, moved or removed item in a supported calendar or mailbox they signed in to, or a plan entry that changed or came due), and a planning pass runs only when something did, at most once in 30 minutes. The lead says once that it checks the calendar or the mail, and the person can stop either. Only ids, times and short titles are kept. A pass is an ordinary run as that person in a hidden conversation that never appears in a list, and their level decides what it may do: suggest offers only tools that read and the plan, draft turns every other call into a request for their approval, and act uses the grants, asking first once the pass has read untrusted text unless they chose otherwise. A reached daily limit stops passes until midnight where the person is, and the page says when they start again, and "Pause for today" stops them until midnight where the person is. The lead also reaches out first, in the person's main conversation with it, as a message marked "On its own" with a push through the usual channels: a morning brief at their brief time (today's calendar, what needs them, what was prepared overnight, up to three suggestions, and nothing at all when there is nothing to say), heads-ups, and ready drafts. Quiet hours hold pushes and heads-ups until they end, and a message with a later time is held until then. At the draft level a prepared draft is the existing approval card and nothing goes out without the person's tap. The same thing is not sent twice in a week, each promise or expected reply is raised once, with where it came from, and again only when its source or due time changes, one that was settled is not raised, something somebody owes the person is looked for at its due time and called missing only after its source was read again, and Useful and Less of this on each message, with Not now and Stop reminding me about this on an open loop, tell the next pass what to leave out. Owners and admins can turn initiative off for one bot.
- **Overnight review.** During quiet hours your lead checks for missed promises and links related reminders. It leaves out personal chats and bots you keep private. Your plan updates automatically. Choose whether to review changes to each bot's notes first. You can undo changes for seven days.
- **Routines.** Give the bot a prompt, a cron schedule, and a time zone, or have another system deliver a signed call. An owner or admin can pause incoming calls without losing the address or its history. The server caps the calls each routine accepts in a UTC day and gives editors a delivery log that stores no request bodies. Each run starts a new conversation or continues the last one.
- **Rules.** Per-bot rules that redact text, ask first, block a call, or stop the run. Starters cover "ask before anything that writes", card numbers and keys, and quiet hours. If you mention a standing rule in a conversation, DroverHand can suggest saving it. A card under your message asks with Yes and No, then becomes one line, Rule added or Rule not added. You can add it with one press. Removing a rule offers Undo, even after you leave the bot editor.
- **Extensions.** An extension is a JSON file that can include a tool server, themes, rules, and extension settings. You can review its contents before importing. After import, grant the tools, add rules to bots, or choose a theme yourself.
- **Bot files.** Save a bot from its menu and import it from **Crew**. You can review its full instructions before importing. The imported bot starts paused with the same tools as a new bot.

### Apps

The apps share [React and React Native code](client/README.md). The Python server serves the browser build at `/`. You can install it from your browser and enable notifications.

Screen headers show where you are, where Back takes you, and which actions you can take. Empty and error states tell you what's missing or what you can do next. Controls have a minimum height of 44 px with touch and 32 px with a desktop pointer. Each screen shows at most one primary action at rest.

Open a project or bot from its card. Extension cards show their tools, themes, and rules. Connection cards show the current status, with actions under **More**. Use the header to add a connection or import an extension. A dialog opens when you replace a key or header. A project page shows its instructions, conversations, and files. Create a project from a dialog or open its edit sheet to change its name and instructions.

#### Android

The Android preview is a signed APK on the [releases page](https://github.com/Forrest-Technologies/droverhand/releases)
for Android 7 or later. You can share text, links, pictures, and documents into DroverHand from other apps, and a share
opened on a cold start still reaches the share screen. If one shared item cannot be read, the rest still arrive and the
screen says how many were left out. A share is cleared when a session or a server changes.
See the [Android guide](client/android/README.md#public-android-prerelease) for release details and checksums.

On Android, expand a notification to read recent replies from a conversation. Updates to the same conversation
share one notification, and updates from several conversations appear together. Tap a notification to open that
conversation in its space. On Android 12 or later, unlock your phone to reply from the notification. A sent reply
joins the stack. If the send cannot be confirmed, the notification keeps what you typed. To show reply text on the
lock screen, turn on **Show message text on the lock screen** under **Notifications**. It starts off.

#### Android companion

The companion is a second, small Android app. It adds a phone's screen, notifications, one chosen folder, and (on
Android 16+) calls through the phone's own SIM to a bot you already talk to. It is built from Kotlin and Jetpack
Compose in [companion/android](companion/android/README.md) and never ships inside the main app, so DroverHand itself
declares no accessibility service.

Every merge to `develop` builds and signs it with the DroverHand Android release key and updates the fixed
[companion release](https://github.com/Forrest-Technologies/droverhand/releases/tag/companion). The release holds
`droverhand-companion.apk` and `droverhand-chromium.zip`, each with a SHA-256 file. The same signed APK is the
`signed-companion-apk` artifact of the
[Android Companion release workflow](https://github.com/Forrest-Technologies/droverhand/actions/workflows/android-companion-release.yml?query=branch%3Adevelop)
and expires after 30 days. The companion installs beside DroverHand, not over it, and is never submitted to Google Play.

#### Apple devices

The [Apple development host](client/apple/README.md) runs the shared screens for local testing.

#### Windows

The Windows app runs on x64 and ARM64. It has the same screens as the other apps and lets bots use folders or the screen of your computer when you share them. Every merge to `develop` that changes the client updates both installers in the [Windows preview release](https://github.com/Forrest-Technologies/droverhand/releases/tag/windows), each with a SHA-256 file. They are not signed, so Windows SmartScreen warns before the first start. See the [Windows guide](client/windows/README.md).

#### Linux

The Linux app runs on x64 and ARM64. It has the same screens as the other apps, without calls and dictation, and lets bots use folders or the screen of your computer when you share them. Sharing the screen needs an X11 session. Every merge to `develop` that changes the client updates the packages in the [Linux preview release](https://github.com/Forrest-Technologies/droverhand/releases/tag/linux), each with a SHA-256 file. The `.deb` is for Ubuntu 24.04. See the [Linux guide](client/linux/README.md).

#### Browser extension

The [Chromium extension](docs/chromium.md) is available as a sideloadable ZIP with a SHA-256 file from the [companion release](https://github.com/Forrest-Technologies/droverhand/releases/tag/companion). Pair a browser directly with your server, choose which bots can use it and pause access from the toolbar. The guide covers desktop Chromium and Quetta on Android.

## Security

We wrote DroverHand so that a bug in feature code shouldn't leak one person's data to another, and a prompt shouldn't be able to give a bot more than you granted.

| Concern | What DroverHand does |
| --- | --- |
| Isolation | PostgreSQL enforces row-level security on space and user data. The application role cannot bypass those policies. |
| Tool access | The model sees only granted tools. A space admin can grant a connected tool directly to a bot. Inherited grants can only narrow access. The server checks each call. |
| Approval | The bot’s approval settings determine when an Ask grant prompts you. Some tools always require approval. |

| Rules | Rules run when a message arrives, before and after a tool call, and before a reply. They match on the tool, its kind, text, built-in patterns (email addresses, card numbers, keys), time of day, or how big the run has grown. A rule can also be one sentence, read by the space's decision model, before a tool or before a reply. A sentence about tools asks a person only for the calls it applies to, or when the check is unsure or fails. The other calls run, and the row records that the check cleared them. |
| Untrusted text | DroverHand treats tool results, web pages, call summaries, transcripts, and tool descriptions as data. They can't change a grant. |
| Secrets | DroverHand encrypts model keys, tool headers, and sign-ins with a key ring on your server, and no endpoint returns them. It scrubs known secrets and common token shapes from tool arguments and results before storing them. |
| Server policy | The operator sets limits for private network access, sandbox network and size, schedules, file sizes, handoff budgets, and open registration. The self-hosted default is loose, for one trusted operator. A stricter preset locks the rules. A space or a bot can tighten a limit but not loosen it. |
| Audit | The audit log records changes to bots, projects, extensions, and spaces, with the person who made them, or the bot and the person it acted for. |
| Web | Content Security Policy, HSTS, no framing, antiforgery tokens, and a sign-in rate limit. |
| Containers | Read-only, all capabilities dropped, `no-new-privileges`. Compose generates the database passwords on first start. DroverHand listens on localhost until you put HTTPS in front of it. |
| Supply chain | Pull requests run CodeQL, secret scanning, dependency and license checks, and workflow and Dockerfile linters. Actions are pinned to commit SHAs, and pull request code doesn't run on self-hosted runners. |

The design notes behind this table are in [docs/architecture](docs/architecture/README.md); start with [tenancy and permissions](docs/architecture/04-tenancy-and-permissions.md) and [auth and secrets](docs/architecture/08-auth-and-secrets.md). [SECURITY.md](SECURITY.md) explains how to report a vulnerability in private.

## Screenshots

These views show the shared React and React Native client running in a browser. The account, bots, messages and activity belong to a disposable sample space.

**Chats** shows the last tool call while the bot works on a follow-up.

<table>
  <tr>
    <td width="74%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/conversation-1280-light.png" />
        <img src="docs/images/readme/conversation-1280-dark.png" width="100%" alt="Desktop view. Sample captain checks the time, drafts an invitation and works on a rain plan." />
      </picture>
    </td>
    <td width="26%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/conversation-360-light.png" />
        <img src="docs/images/readme/conversation-360-dark.png" width="100%" alt="Phone view. Sample captain checks the time, drafts an invitation and works on a rain plan." />
      </picture>
    </td>
  </tr>
</table>

**Crew** shows who reports to whom. Choose **Chat** to talk to a bot or **Edit** to change its setup.

<table>
  <tr>
    <td width="74%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/crew-1280-light.png" />
        <img src="docs/images/readme/crew-1280-dark.png" width="100%" alt="Desktop view. Sample crew with a reviewer reporting to the scout and the scout reporting to the captain." />
      </picture>
    </td>
    <td width="26%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/crew-360-light.png" />
        <img src="docs/images/readme/crew-360-dark.png" width="100%" alt="Phone view. Sample crew with a reviewer reporting to the scout and the scout reporting to the captain." />
      </picture>
    </td>
  </tr>
</table>

**Edit bot** is where you set the bot’s instructions, model and permissions.

<table>
  <tr>
    <td width="74%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/bot-editor-1280-light.png" />
        <img src="docs/images/readme/bot-editor-1280-dark.png" width="100%" alt="Desktop view. Sample captain’s bot editor with instructions and a setting search." />
      </picture>
    </td>
    <td width="26%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/bot-editor-360-light.png" />
        <img src="docs/images/readme/bot-editor-360-dark.png" width="100%" alt="Phone view. Sample captain’s bot editor with instructions and a setting search." />
      </picture>
    </td>
  </tr>
</table>

**Tools** beside a bot opens its grants. Choose **Built in** to review access by tool.

<table>
  <tr>
    <td width="74%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/tool-grants-1280-light.png" />
        <img src="docs/images/readme/tool-grants-1280-dark.png" width="100%" alt="Desktop view. Sample captain’s built-in tools with individual allow, ask and off grants." />
      </picture>
    </td>
    <td width="26%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/tool-grants-360-light.png" />
        <img src="docs/images/readme/tool-grants-360-dark.png" width="100%" alt="Phone view. Sample captain’s built-in tools with individual allow, ask and off grants." />
      </picture>
    </td>
  </tr>
</table>

<details>
<summary>Refresh the screenshots</summary>

With Docker running, sync the Python environment with `(cd backend && uv sync --locked)` and build the client with `(cd client && npm ci && npm run browser)`. The [browser helper](client/browser/playwright.mjs) needs a local Playwright module and Chromium. Set `DROVER_PLAYWRIGHT` and `PLAYWRIGHT_CHROMIUM_EXECUTABLE` if it cannot find them.

Run the [sample scenes](docs/images/readme/scenes.mjs) from the repository root.

```sh
node client/integration/duo-host.mjs --readme
```

This starts a temporary database, Python API, worker and local sample model. It captures each screen at 1280 and 360 pixels in light and dark mode, then removes the temporary stack.

</details>

## Quick start

You need Docker with Compose. Compose builds the image from source on your machine. CI builds it within a 2 GB memory limit.

```sh
git clone https://github.com/Forrest-Technologies/droverhand.git
cd droverhand
docker compose up --build
```

The log prints a one-time setup code. Open [localhost:8080/setup](http://localhost:8080/setup), enter the code, and create your owner account. Compose generates the database passwords and keeps them in Docker volumes.

**Connect a model.** Pick a provider and paste its key, or sign in if it offers that option. If you sign in by code, Cancel stops the server from checking for approval. If approval is already being saved, check Models for the result. For a server that supports the chat completions API, choose **Compatible endpoint** and enter the base address. The key is optional there. Select **Test connection**, then **Use this connection**. DroverHand stores the key encrypted and won't show it again.

**Choose the memory models.** Mem0 is a required part of the stack and starts with everything else. It keeps what your bots learn from your conversations. In **Settings → Memory models**, choose a chat model and an embedding model for it. Until then it learns nothing, and bots still answer whenever it is unavailable. See [Memory service](docs/self-hosting.md#memory-service).

**Start a chat.** Name your lead bot, choose its model and select **Create bot**. Try asking “Write a short invitation to a Friday night walk. Include a backup plan for rain.” If you left setup early, open **Connections → Models** to add a model and **Crew → New bot** to create the bot.

**Connect a tool server.** In **Connections → Tools**, add the server's MCP address. Choose no authentication, a header, or a sign-in. In **Crew**, choose **Tools** beside the bot to grant access.

**Connect a phone provider.** In **Connections → Phone**, add a phone provider and test its key. Grant **Place a
phone call**, **Check a phone call**, and **Read a call transcript** to a bot. Choose **Ask me first** or **Call without
asking** for placing calls. The [phone setup guide](docs/phone-calls.md) covers connecting Bland and making the first
call. Calls are off in the hosted preset.

**Set up a live avatar.** Connect Simli or Talking Avatar under Voice and choose a face for each bot in its Look settings. See the [live avatar setup](docs/self-hosting.md#live-avatars).

**Reach it from another device.** Point a domain at the machine, open ports 80 and 443, and start DroverHand behind the bundled HTTPS proxy:

```sh
DROVER_DOMAIN=drover.example.org docker compose -f compose.yaml -f compose.proxy.yaml up --build
```

To upgrade, check out a newer commit and run the same command. Migrations run before the server starts. An older install is backed up and converted automatically by that same command; [the upgrade guide](docs/python-backend/upgrade.md) says what changes and where the backup is. `docker compose down` keeps your data, and `docker compose down --volumes` deletes it.

Back up the database, key ring, files, and secrets volumes together. Without the key ring, a database backup can't decrypt your stored keys.

The [self-hosting guide](docs/self-hosting.md) covers sandboxes, web search, HTML previews, running behind your own proxy, backup and restore, and moving to another machine.

<details>
<summary>Build and test from source (Python 3.13 and Node.js)</summary>

Set `DROVER_TEST_POSTGRES` to a test database or run `eval "$(scripts/dev-postgres.sh start)"` from the repository root to start [a local test instance](scripts/dev-postgres.sh). To run the backend tests in parallel, name one server for each worker in `DROVER_TEST_POSTGRES`, separated by spaces, and add `-n` with their number.

```sh
(cd backend && uv run ruff check && uv run ruff format --check && uv run mypy && uv run pytest -q)
(cd client && npm ci && npm run check && npm run browser)

NativeClient__Path=client/dist/browser uv run --project backend python -m drover
```

The last command assumes a configured server. It serves the browser build from `NativeClient__Path`.

</details>

## Architecture

```mermaid
flowchart LR
    subgraph clients["Shared React clients"]
        web["Browser<br/>React"]
        desktop["Windows and Linux"]
        mobile["Android & Apple apps<br/>React Native"]
    end

    subgraph server["DroverHand server (Python 3.13)"]
        api["API, sign-in,<br/>live event streams"]
        engine["Engine<br/>runs, tool gate,<br/>grants, rules, handoffs"]
        agents["Agent runtime"]
        workers["Run workers<br/>and scheduler"]
    end

    db[("PostgreSQL<br/>row-level security")]
    vault[("Key ring<br/>and files")]
    models["Model providers<br/>chat completions"]
    mcp["MCP tool servers"]
    sandbox["Sandbox provider<br/>optional"]
    search["Web search service<br/>optional"]

    web <--> api
    desktop <--> api
    mobile <--> api
    api <-->|"Messages and run events"| db
    workers <-->|"Jobs and progress"| db
    workers --> engine
    engine --> agents
    agents --> models
    engine --> db
    engine --> vault
    engine --> mcp
    engine --> sandbox
    engine --> search
```

When you send a message, the API records it and queues a run. A worker loads the bot’s instructions and grants, calls the model through the [agent runtime](backend/drover/agents), and checks tool calls. The client follows the event stream and can resume from its last event after a disconnect.

Follow a message through the [run lifecycle](docs/architecture/03-run-lifecycle.md) or browse the [architecture index](docs/architecture/README.md) and [decision records](docs/adr/README.md).

## Roadmap

The [public roadmap board](https://plan.forresttech.net/share/view/c0cf8abb-fcb5-4228-9d61-55648dacb731) shows planned features and what is in progress. It is read-only and needs no account. The [roadmap](ROADMAP.md) describes the goals. Find current work by area in [capabilities](docs/capabilities.md). Each issue holds its acceptance criteria and status.

## Contributing

Bug reports and fixes help the most right now. Pick an issue whose acceptance criteria you can meet and open one pull request for it. The [good first issues](docs/roadmap.md#good-first-issues) are a good place to start.

Read the project guides before you write code.

- [AGENTS.md](AGENTS.md), the rules you can't see in the code: tenancy, permissions, secrets.
- [CODE_STYLE.md](CODE_STYLE.md), the Python and TypeScript style guide.
- [DESIGN.md](DESIGN.md) for any change someone will see.

See [docs/architecture](docs/architecture/README.md) for the design and [docs/adr](docs/adr/README.md) for the decisions behind it. Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).

## License

Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
