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
  <a href="https://github.com/Forrest-Technologies/droverhand/releases"><img src="https://img.shields.io/github/v/release/Forrest-Technologies/droverhand?include_prereleases&label=android%20preview" alt="Latest Android preview release" /></a>
</p>

> [!NOTE]
> DroverHand was formerly called Drover. Existing installations keep their database, configuration, keys, and app identifiers when upgrading.

> DroverHand is still in early development. Screens change often, and some features are incomplete. Bug reports and fixes are welcome. See [Contributing](#contributing).

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#features">Features</a> ·
  <a href="#security">Security</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#roadmap">Roadmap</a> ·
  <a href="docs/self-hosting.md">Self-hosting guide</a>
</p>

Give each bot a model, instructions, and permission to use specific tools. Choose where it sits in the bot tree, then chat with it in a browser or on Android. Bots can use MCP tools, read web pages, keep notes, run on a schedule, or hand work to other bots. Connect a sandbox provider to let a bot run commands on its own machine.

DroverHand checks the bot's permissions on the server every time it calls a tool.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/conversation-light.png" />
    <img src="docs/images/readme/conversation-dark.png" width="900" alt="DroverHand in a browser with a sample conversation. The status bar below the message field shows the current model." />
  </picture>
</p>

## The idea

We wanted an assistant we could change. When you host DroverHand, you choose which tools to connect, how long to keep your data, and what your bots can do. The source is available under Apache 2.0.

DroverHand protects each person's data and encrypts stored credentials. Private network access is open by default so models on your network work out of the box. You can restrict that access in the server settings. Each provider has its own adapter project.

## Features

See the [roadmap](#roadmap) for planned work. The [capabilities page](docs/capabilities.md) links each area to its open issues.

### Bots

Pick a bot in the crew list to open its main conversation. A bot can hand work to a bot below it and wait for an answer. When the handoff ends, its asking bot, task, outcome, and bounded answer are kept as one compact note in the target bot's main conversation for the same person. That bot can use the note as quoted context in a later run, and the note reaches the memory provider with the next completed run in that chat. A client that does not know the part shows the note's plain text instead of an empty row. The asking card can open the target chat at the note, and both cards open the full handoff conversation. People who cannot read the asking conversation cannot read its note. Posting, editing, regenerating, switching versions, and retrying are disabled in the handoff conversation itself.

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

Open **Account → Appearance** to compare ten themes in dark, light, or black mode. Front Office is the default. Try Paper Ledger for long reads, Workbench for larger text, or Quiet Hours for muted colors. Night Yard, Signal Room, Blueprint, and Foundry offer different takes on a technical workspace. Candy Circuit has bright pastels and Green Screen has terminal-style headings. Your theme, mode, and accent sync across devices when you sign in. Offline changes sync when the server is reachable.

**Background on this device** follows the theme unless you pick a plain surface, dots, a grid, or ruled lines. Dots and grids also have a gentle fade option. With reduced motion enabled, the pattern stays still.

Code, tables, diffs, logs, and binary data have their own display formats. You can wrap lines and open blocks full screen. Blocks over 400 lines or 64 KiB show a preview until you ask for the rest.

Search your conversations or export one as Markdown or JSON. Drop files anywhere in a conversation or paste a picture into it. DroverHand extracts text from PDF and office documents for the model. Large pictures get a static preview up to 480 pixels on the longest side. Download saves the original. A drop accepts the first 100 files, and pasted pictures are limited to 64 MiB and 32 million pixels. If an attachment is rejected, DroverHand tells you why.

Use projects to group conversations around shared files. When you configure a separate preview domain, HTML the bot writes opens there, away from your session cookies.

Open **Instructions** from the account menu to write instructions once for every bot. Owners and admins add named blocks for the space, put them in order, and turn each one on or off; members can read them. Each person picks a style (Brief, Plain language, or Step by step to start from, then edit it), and every bot that answers them writes in it, in every space. A bot reads its own instructions first, then its project's, then the space's, then your style. A bot can be set to ignore the space's blocks in the bot editor, and its activity names the blocks it was given. None of it changes a tool, rule, or limit.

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

To enable sandboxes, add the provider key to `.env` and restart. The status page confirms setup or tells you which setting is missing. A bot with a sandbox can run commands, read and write files, and send files back to you.

If the sandbox has a screen, the bot can use it and hand it over when you need to act, such as signing in. For one value in one field, the bot asks in a secure card instead: the value goes straight to the sandbox screen and never enters the conversation or the bot's model context. You can click or drag with a mouse or touch, long-press to right-click, and scroll with two fingers. Held buttons release after 10 seconds idle or 60 seconds total. The screen queues up to eight waiting touches and limits input per person and space.

A secure card keeps the run and shared screen waiting until its submission finishes. If the server stops after the value may have been typed, recovery reports that typing was not confirmed and never types the value again.

Open a bot's sandbox page to watch its screen, use its terminal, pause or resume it, rebuild it, or turn it off. Uploads need a writable directory. If the destination is unavailable, DroverHand returns HTTP 503 with `storage_unavailable` and asks you to contact the server administrator. When upgrading, check that `Files__Path` points to the persistent upload volume.

### Models and cost

Use the built-in hosted provider, or any server that speaks the chat completions API, including one on your own network. You can pick a named provider, paste a key, or sign in where the provider offers it. You can set fallback models for a whole space or for one bot. Streamed replies keep their final token totals, including on Anthropic connections. The Usage screen shows cost per run and per bot.

### Memory, routines, rules, and extensions

- **Memory.** A bot keeps notes per person. You can read, search, edit, remove, restore, and save them from the conversation, write notes once for all of your bots, and bring notes in from a text or a file after a review. Self-hosted operators can [connect Honcho](docs/self-hosting.md#memory-service) so a bot can learn from private conversations and recall facts in later chats.
- **Initiative.** Each bot keeps a private game plan for each person. The person chooses whether the bot stays off, suggests, drafts, or acts within its existing grants, what it may read, quiet hours, a brief time, and no limit or a daily cost or token budget. Today's use stays visible, and a call with no catalog price counts as using the rest of a cost budget, which the page says. The person can read, add, change, and remove every plan entry on the bot's page. A bot thinks ahead for the person on its own, started by a change or by their brief time and never by a blind timer: a check in code, with no model call, compares what changed (their conversations with the bot, the plan, and the read tools they marked as change feeds), and a planning pass runs only when something did, at most once in 30 minutes. A pass is an ordinary run as that person in a hidden conversation that never appears in a list, and their level decides what it may do: suggest offers only tools that read and the plan, draft turns every other call into a request for their approval, and act uses the grants, asking first once the pass has read untrusted text unless they chose otherwise. A spent daily budget stops passes until the next day, and "Pause for today" stops them until midnight where the person is. A bot also reaches out first, in the person's main conversation with it, as a message marked "On its own" with a push through the usual channels: a morning brief at their brief time (today's calendar, what needs them, what was prepared overnight, up to three suggestions, and nothing at all when there is nothing to say), heads-ups, and ready drafts. Quiet hours hold pushes and heads-ups until they end, and a message with a later time is held until then. At the draft level a prepared draft is the existing approval card and nothing goes out without the person's tap. The same thing is not sent twice in a week, a loop the person puts down is not raised again until it changes, and Useful and Less of this on each message, with Not now and Stop reminding me about this on an open loop, tell the next pass what to leave out. Owners and admins can turn initiative off for one bot.
- **Routines.** Give the bot a prompt, a cron schedule, and a time zone, or have another system deliver a signed call. An owner or admin can pause incoming calls without losing the address or its history. The server caps the calls each routine accepts in a UTC day and gives editors a delivery log that stores no request bodies. Each run starts a new conversation or continues the last one.
- **Rules.** Per-bot rules that redact text, ask first, block a call, or stop the run. Starters cover "ask before anything that writes", card numbers and keys, and quiet hours. If you mention a standing rule in a conversation, DroverHand can suggest saving it. A card under your message asks with Yes and No, then becomes one line, Rule added or Rule not added. You can add it with one press. Removing a rule offers Undo, even after you leave the bot editor.
- **Extensions.** An extension is a JSON file that can include a tool server, themes, rules, and extension settings. You can review its contents before importing. After import, grant the tools, add rules to bots, or choose a theme yourself.
- **Bot files.** Save a bot from its menu and import it from the Bots screen. You can review its full instructions before importing. The imported bot starts paused with the same tools as a new bot.

### Apps

The web and Android apps share a client. The server hosts the WebAssembly build at `/`. You can install it from your browser and enable notifications.

Screen headers show where you are, where Back takes you, and which actions you can take. Empty and error states tell you what's missing or what you can do next. Controls have a minimum height of 44 px with touch and 32 px with a desktop pointer. Each screen shows at most one primary action at rest.

Open a project or bot from its card. Extension cards show their tools, themes, and rules. Connection cards show the current status, with actions under **More**. Use the header to add a connection or import an extension. A dialog opens when you replace a key or header. A project page shows its instructions, conversations, and files. Create a project from a dialog or open its edit sheet to change its name and instructions.

The Android preview is a signed APK on the [releases page](https://github.com/Forrest-Technologies/droverhand/releases)
for Android 7 or later. You can share text, links, pictures, and documents into DroverHand from other apps, and a share
opened on a cold start still reaches the share screen. If one shared item cannot be read, the rest still arrive and the
screen says how many were left out. A share is cleared when a session or a server changes.
Notifications go through a push distributor you choose. The [Android guide](docs/android-preview.md) has the setup.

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

#### Windows

The Windows app runs on x64 and ARM64. It has the same screens as the other apps and lets bots use folders or the screen of your computer when you share them. Every merge to `develop` that changes the client updates both installers in the [Windows preview release](https://github.com/Forrest-Technologies/droverhand/releases/tag/windows), each with a SHA-256 file. They are not signed, so Windows SmartScreen warns before the first start. See the [Windows guide](client/windows/README.md).

#### Linux

The Linux app runs on x64 and ARM64. It has the same screens as the other apps, without calls and dictation, and lets bots use folders or the screen of your computer when you share them. Sharing the screen needs an X11 session. Every merge to `develop` that changes the client updates the packages in the [Linux preview release](https://github.com/Forrest-Technologies/droverhand/releases/tag/linux), each with a SHA-256 file. The `.deb` is for Ubuntu 24.04. See the [Linux guide](client/linux/README.md).

The [Chromium extension](docs/chromium.md) is available as a sideloadable ZIP with a SHA-256 file from the [companion release](https://github.com/Forrest-Technologies/droverhand/releases/tag/companion). Pair a browser directly with your server, choose which bots can use it and pause access from the toolbar. The guide covers desktop Chromium and Quetta on Android.

On Android, expand a notification to read recent replies from a conversation. Updates to the same conversation
share one notification, and updates from several conversations appear together. Tap a notification to open that
conversation in its space. On Android 12 or later, unlock your phone to reply from the notification. A sent reply
joins the stack. If the send cannot be confirmed, the notification keeps what you typed. To show reply text on the
lock screen, turn on **Show message text on the lock screen** under **Notifications**. It starts off.

## Security

We wrote DroverHand so that a bug in feature code shouldn't leak one person's data to another, and a prompt shouldn't be able to give a bot more than you granted.

| Concern | What DroverHand does |
| --- | --- |
| Isolation between people | Each row belongs to a space or a person, and PostgreSQL row-level security enforces that. The app's database role can't bypass the policies, and a test fails CI if a table has no policy. |
| What a bot may do | DroverHand only sends a model the tools its bot is granted. A child bot can't have more than its parent. The tool gate reads the grant again when the call happens. |
| Approval | Set a grant to Ask and the run waits for a person to approve or deny the call. |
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

<table>
  <tr>
    <td width="50%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/crew-light.png" />
        <img src="docs/images/readme/crew-dark.png" alt="Sample captain with Sample research and Sample writer beneath it. Sample fact check reports to Sample research." />
      </picture>
      <p>The bot tree. Each bot can manage the bots below it.</p>
    </td>
    <td width="50%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/bot-editor-light.png" />
        <img src="docs/images/readme/bot-editor-dark.png" alt="Settings for the sample bot, grouped by task." />
      </picture>
      <p>The bot editor. Choose a section to change how the bot works.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/tool-grants-light.png" />
        <img src="docs/images/readme/tool-grants-dark.png" alt="Built-in tools with Off, Ask, and Allow controls." />
      </picture>
      <p>Tool grants. See which tools the bot can use and where it needs approval.</p>
    </td>
    <td width="50%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/rules-light.png" />
        <img src="docs/images/readme/rules-dark.png" alt="The sample approval rule and the controls to test a tool call." />
      </picture>
      <p>Rules. Check how the bot would handle a tool call.</p>
    </td>
  </tr>
</table>

<details>
<summary>On a phone</summary>

<table>
  <tr>
    <td width="20%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/conversation-phone-light.png" />
        <img src="docs/images/readme/conversation-phone-dark.png" alt="A conversation with a sample bot at work." />
      </picture>
    </td>
    <td width="20%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/crew-phone-light.png" />
        <img src="docs/images/readme/crew-phone-dark.png" alt="Sample captain with Sample research and Sample writer beneath it. Sample fact check reports to Sample research." />
      </picture>
    </td>
    <td width="20%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/bot-editor-phone-light.png" />
        <img src="docs/images/readme/bot-editor-phone-dark.png" alt="Settings for the sample bot, grouped by task." />
      </picture>
    </td>
    <td width="20%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/tool-grants-phone-light.png" />
        <img src="docs/images/readme/tool-grants-phone-dark.png" alt="Built-in tools with Off, Ask, and Allow controls." />
      </picture>
    </td>
    <td width="20%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/rules-phone-light.png" />
        <img src="docs/images/readme/rules-phone-dark.png" alt="The sample approval rule and the controls to test a tool call." />
      </picture>
    </td>
  </tr>
</table>
</details>

These screenshots show the web app at 1280 and 360 pixels wide with a sample account.

## Quick start

You need Docker with Compose. Compose builds the image from source on your machine. CI builds it within a 2 GB memory limit.

```sh
git clone https://github.com/Forrest-Technologies/droverhand.git
cd droverhand
docker compose up --build
```

The log prints a one-time setup code. Open [localhost:8080/setup](http://localhost:8080/setup), enter the code, create your account, and connect a model. Compose generates the database passwords and keeps them in Docker volumes.

**Connect a model.** Pick a provider and paste its key, or sign in if it offers that option. If you sign in by code, Cancel stops the server from checking for approval. If approval is already being saved, check Models for the result. For a server that supports the chat completions API, choose **Compatible endpoint** and enter the base address. The key is optional there. Select **Test connection** to check your settings. DroverHand stores the key encrypted and won't show it again.

**Connect a tool server.** In Tool connections (`/tools`), add the server's MCP address. Choose no authentication, a header, or a sign-in. Then grant its tools to a bot in the bot editor (`/bots`).

**Connect a phone provider.** In Tool connections (`/tools`), add a phone provider and test its key. Grant **Place a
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

```sh
cd backend && uv run ruff check && uv run ruff format --check && uv run mypy && uv run pytest -q
cd client && npm ci && npm run check
cd client && npm run browser                  # builds client/dist/browser
NativeClient__Path=client/dist/browser uv run --project backend python -m drover
```

The server serves the browser client from the folder in `NativeClient__Path`.

</details>

## Architecture

```mermaid
flowchart LR
    subgraph clients["Clients: shared React codebase"]
        web["Web app<br/>React"]
        mobile["Android & Apple apps<br/>React Native"]
    end

    subgraph server["DroverHand server: Python 3.13"]
        api["API, sign-in,<br/>live event streams"]
        engine["Engine<br/>runs, tool gate,<br/>grants, rules, handoffs"]
        agents["Bot runtime<br/>Microsoft Agent Framework"]
        workers["Run workers<br/>and scheduler"]
    end

    db[("PostgreSQL<br/>row-level security")]
    vault[("Key ring<br/>and files")]
    models["Model providers<br/>chat completions"]
    mcp["MCP tool servers"]
    sandbox["Sandbox provider<br/>optional"]
    search["Web search service<br/>optional"]

    web -->|"HTTPS: JSON and server-sent events"| api
    mobile -->|"HTTPS: JSON and server-sent events"| api
    api --> engine
    workers --> engine
    engine --> agents
    agents --> models
    engine --> db
    engine --> vault
    engine --> mcp
    engine --> sandbox
    engine --> search
```

Microsoft Agent Framework (`agent-framework-core`) provides DroverHand's agent loop. Each bot runs as a framework agent. DroverHand plugs its own parts into the framework's extension points: PostgreSQL chat history and session storage, context providers for memory notes and project instructions, middleware that checks each tool call against the bot's grants, and approval requests for tools set to Ask. All framework code lives in `backend/drover/agents`. [The agent framework notes](docs/architecture/14-agent-framework.md) list what DroverHand uses and why.

A run is a job on the server with a stored event log. The apps send what you asked for and draw what the server reports, so a dropped connection picks up where it left off. Permissions sit outside the model: grants narrow down the bot tree and DroverHand checks them when a call happens, so a prompt injection reaches no further than the bot's grants. Isolation sits in the database, where each transaction carries its identity and a missing identity returns no rows. Model, tool, sandbox, memory, search, push, file, phone, and secret providers each sit behind a DroverHand-owned protocol with offline conformance tests.

More detail: [repository layout](docs/architecture/01-solution-layout.md), [run lifecycle](docs/architecture/03-run-lifecycle.md), [MCP](docs/architecture/06-mcp.md), [sandboxes](docs/architecture/07-sandbox.md), and the [decision records](docs/adr/README.md).

## Roadmap

The plan is in [docs/roadmap.md](docs/roadmap.md). Each piece of work is an issue under the [roadmap label](https://github.com/Forrest-Technologies/droverhand/issues?q=label%3Aroadmap), and the issue holds its status. [ROADMAP.md](ROADMAP.md) has the larger phases.

`conversation.show` checks each reply against policy limits, syncs to existing spaces on upgrade when the built-in catalog changes without overriding denials or removals, is offered during both ordinary runs and live voice calls when granted, and guides bots to render board snapshots for live or refreshing asks instead of sandbox HTML or screenshots unless a file or web page is explicitly requested. People answer using the words shown on the card, and the app displays the stored card in the conversation ([design](docs/ux/agent-cards.md), [#880](https://github.com/Forrest-Technologies/droverhand/issues/880)). Board links must use an absolute `https` address with an ASCII authority and are normalized before storage.

Planned features include:

- Reactions that reach the bot as feedback, approve and cancel, and free emoji with a picker; the reaction bar, stored reactions, and the chips under a message are in ([#1275](https://github.com/Forrest-Technologies/droverhand/issues/1275), [#361](https://github.com/Forrest-Technologies/droverhand/issues/361), [#730](https://github.com/Forrest-Technologies/droverhand/issues/730)).
- An output pane next to the conversation that keeps the draft or code a bot is working on in view ([#879](https://github.com/Forrest-Technologies/droverhand/issues/879)).
- A tool server's answer as an interactive card in the conversation ([#510](https://github.com/Forrest-Technologies/droverhand/issues/510)).
- Code and output that read the same everywhere they show: one block with copy, wrap, save and collapse, folding JSON, whole commands, and before and after as one difference ([design](docs/ux/pretty-display.md), [#595](https://github.com/Forrest-Technologies/droverhand/issues/595)).
- Bots that can ask you to pick an answer or write your own, or request a credential they can use without reading it ([#544](https://github.com/Forrest-Technologies/droverhand/issues/544), [#207](https://github.com/Forrest-Technologies/droverhand/issues/207), [#885](https://github.com/Forrest-Technologies/droverhand/issues/885)).

## Contributing

Bug reports and fixes help the most right now. Pick an issue whose acceptance criteria you can meet and open one pull request for it. The [good first issues](docs/roadmap.md#good-first-issues) are a good place to start.

Read the project guides before you write code.

- [AGENTS.md](AGENTS.md), the rules you can't see in the code: tenancy, permissions, secrets.
- [CODE_STYLE.md](CODE_STYLE.md), the Python and TypeScript style guide.
- [DESIGN.md](DESIGN.md) for any change someone will see.

See [docs/architecture](docs/architecture/README.md) for the design and [docs/adr](docs/adr/README.md) for the decisions behind it. Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).

## License

Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).

A message menu offers **Reply** on a stored message. Its quote appears above the message field and the sent reply, links back to the source, and is passed to the bot as quoted reference text.
