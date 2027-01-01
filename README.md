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
  <a href="https://github.com/Forrest-Technologies/droverhand/releases"><img src="https://img.shields.io/github/v/release/Forrest-Technologies/droverhand?include_prereleases&label=latest%20preview" alt="Latest preview release" /></a>
</p>

> [!NOTE]
> DroverHand was formerly called Drover. Existing installations keep their database, configuration, keys, and app identifiers when upgrading.

> DroverHand is still in early development. Screens change often, and some features are incomplete. Bug reports and fixes are welcome. See [Contributing](#contributing).

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#screenshots">Screenshots</a> ·
  <a href="#features">Features</a> ·
  <a href="#apps">Apps</a> ·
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

- **Crew.** Bots report to each other in a tree. A bot can hand work to one below it and use the answer. Every handoff leaves a note in the other bot's main chat, and both cards open the full handoff.
- **Starter templates.** Start from a template or from nothing. Export a bot to a file and import it somewhere else. An imported bot starts paused.
- **Mentions.** Type `@` in a chat to bring in another bot. It answers with its own grants, so a mention gives neither bot more access.
- **A face of its own.** Design a character, upload a picture, or generate one from a description with a connected image model. The face shows whether the bot is thinking, writing, using a tool or waiting, and the same state shows in words.
- **Limits.** Cap tokens, cost and handoffs. When a run reaches a limit, its card names the limit.

### Conversations

- **See the work.** Replies stream in and each turn lists what the bot did. Open a tool call to read its arguments and result. Leave, come back on another device, and the run has carried on.
- **Steer it.** Edit a message, regenerate a reply, quote a message, open a side chat or answer a [card](docs/ux/agent-cards.md). Approvals wait in the chat for your answer.
- **Private chats.** Start a chat without choosing a bot. DroverHand names it after the first reply.
- **Files and pages.** Drop in files or paste a picture. **Files** holds what your bots made, with earlier versions. **Pages** holds the pages a bot keeps up to date for you.
- **Find things.** Search every conversation, find words in one, or use **Jump** to go to a bot, chat or setting.
- **Projects.** Group chats around shared files and instructions. Shared project boards for people and bots are [available when the operator turns them on](docs/architecture/26-project-boards.md).
- **Appearance.** Choose Front Office or Daybreak in dark, light or black, and pick an accent. Extensions can add more themes.

### Phone calls

A bot can call a phone number for you. It uses the number and task you agreed on, then reads back the result and transcript.

| Route | What you need |
| --- | --- |
| **Through a provider's API** | A Bland key under **Connections → Phone**. It works from any device. |
| **Through your own Android phone** | The [companion](#android-companion) on Android 16 or later, a SIM, [Shizuku](https://shizuku.rikka.app/guide/setup/) and a Live voice model. The call goes out on your own number. |

Both routes use the same tools and grants. Set **Place a phone call** to ask first, and a card shows the number, task and time limit before anything is dialed. DroverHand refuses emergency and known premium-rate numbers. Calls through an Android phone are new. They have been confirmed on a OnePlus phone, and other models are untested. See the [phone call guide](docs/phone-calls.md).

You can also talk to a bot inside the app, with captions and an optional live avatar.

### Your phone and computers

Pair a device under **Computers** and choose which bots may use it. It stays off until you turn it on. A bot asks in the chat before it uses your screen, and you can pause or stop it at any time.

| Device | What a bot can do | How you stop it |
| --- | --- | --- |
| **Android phone** | Open apps, read the screen, tap, type and scroll through the companion's accessibility service. Read notifications and use one folder, if you allow them. | **Stop** in the notification, or touch the screen |
| **Windows, macOS and Linux** | Use the apps you allow, often in the background. Use folders you share and run commands in them. | **Esc** from any app, or the bar in DroverHand |
| **Chromium browser** | Use the browser you paired through the [extension](docs/chromium.md) | **Stop** on the page, or **Pause access** in the extension |

Bots can't control an iPhone or iPad. Linux needs an X11 session to share its screen.

A bot can also have a computer of its own. Compose builds a local [sandbox](docs/self-hosting.md#sandboxes) where it can run commands, keep files and use a screen. You can watch, open its terminal or take over. When it needs a password, a secure card sends the value straight to the sandbox screen and keeps it out of the conversation and the model.

### Tools and skills

- **Tool servers.** Connect an MCP server from the ready list or by address, with a header, a sign-in or no authentication. You can also turn an OpenAPI description into tools. If a server changes a tool, DroverHand marks its grants for review.
- **Built-in tools.** Web pages and search, memory, knowledge, image creation, phone calls, handoffs and crew management. Web search uses the service you configure.
- **Skills.** Write a how-to once and give it to any bot. A skill is a `SKILL.md` file, and a bot can suggest one for you to review.
- **Knowledge.** Keep linked pages that bots can search and read. Share a base or attach it to a project.
- **Extensions.** One JSON file can carry a tool server, themes and rules. You review its contents before importing it.

### Models and cost

Connect a hosted provider with a key, sign in where the provider offers it, or use any server that speaks the chat completions API, including one on your own network. Set fallback models for a space or a bot. **Usage** shows tokens and cost by bot and model.

### Memory and initiative

- **Memory.** A bot keeps notes for each person. You can read, edit, remove and restore them. On your own server, bots also learn from private conversations through [Mem0](docs/self-hosting.md#memory-service).
- **Initiative.** One bot leads for you. It can watch for missed promises, upcoming events and failed runs, write a morning brief and prepare drafts. You choose whether it stays off, suggests, drafts or acts, and set quiet hours and a daily limit. **Why this?** explains any message it starts.
- **Overnight review.** During quiet hours your lead looks back over the day and tidies its plan. You can undo its changes for seven days.
- **Routines.** Run a prompt on a schedule or from a signed webhook. Pause it, cap its calls and review its deliveries.
- **Rules.** Redact text, ask first, block a call or stop a run. Say a standing rule in a chat and DroverHand offers to save it.

## Apps

Every app shows the same screens from [shared React and React Native code](client/README.md). All of them are previews.

| Device | Get it | Calls with a bot | Lets bots use the device |
| --- | --- | :---: | :---: |
| **Browser** | Open your server's address. You can install it and turn on notifications. | Yes | With the [extension](docs/chromium.md) |
| **Android 7+** | [APK](https://github.com/Forrest-Technologies/droverhand/releases?q=android-play&expanded=true). Take `droverhand-direct` or `droverhand-play`, then stay with it: [they are signed with different keys](client/android/README.md#public-android-prerelease). | Yes | With the [companion](#android-companion) |
| **iPhone and iPad, iOS 17+** | TestFlight, for internal testers | Yes | No |
| **macOS 14+, Apple silicon** | [Notarized DMG](https://github.com/Forrest-Technologies/droverhand/releases?q=macos&expanded=true) | Yes | Yes, screen from macOS 14.4 |
| **Windows, x64 and ARM64** | [Installer](https://github.com/Forrest-Technologies/droverhand/releases/tag/windows). It is not signed, so SmartScreen warns first. | Yes | Yes |
| **Linux, x64 and ARM64** | [`.deb` for Ubuntu 24.04 or an archive](https://github.com/Forrest-Technologies/droverhand/releases/tag/linux) | No | Yes, screen on X11 |

Merges to `develop` that change the client update these previews. The [Android](client/android/README.md), [iOS and Mac](docs/ios-release.md), [Windows](client/windows/README.md) and [Linux](client/linux/README.md) guides cover builds and releases.

On Android you can share text, links, pictures and documents into DroverHand and reply from a notification. Notifications leave message text out until you change **Notification previews** in Settings.

### Android companion

The [companion](companion/android/README.md) is a small second app for Android 11 or later. It offers your phone's screen, notifications, one folder and SIM calls to the bots you choose. Each one is a separate switch and starts off. DroverHand itself asks for no accessibility access.

1. Install `droverhand-companion.apk` from the [companion release](https://github.com/Forrest-Technologies/droverhand/releases/tag/companion).
2. In DroverHand, open **Computers**, choose **Add a computer** and copy the address and code.
3. Paste them in the companion, pair the phone and turn on what you want to share.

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

Every name, message and number here belongs to a made-up sample space.

### On every device

<table>
  <tr>
    <td width="34%" align="center" valign="top">
      <img src="docs/images/readme/android-chat-dark.png" width="100%" alt="Android phone. Sample captain's chat with a night walk plan and an invitation." /><br />
      <strong>Android</strong>
    </td>
    <td width="33%" align="center" valign="top">
      <img src="docs/images/readme/companion-dark.png" width="100%" alt="Android companion on a paired phone, with its screen offered to bots." /><br />
      <strong>Android companion</strong>
    </td>
    <td width="33%" align="center" valign="top">
      <img src="docs/images/readme/iphone-chat-dark.png" width="100%" alt="Placeholder for the iPhone screenshot." /><br />
      <strong>iPhone</strong>
    </td>
  </tr>
</table>

<table>
  <tr>
    <td width="50%" align="center" valign="top">
      <img src="docs/images/readme/android-tablet-dark.png" width="100%" alt="Android tablet. The chat list beside Sample captain's chat." /><br />
      <strong>Android tablet</strong>
    </td>
    <td width="50%" align="center" valign="top">
      <img src="docs/images/readme/ipad-chat-dark.png" width="100%" alt="Placeholder for the iPad screenshot." /><br />
      <strong>iPad</strong>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <img src="docs/images/readme/windows-call-light.png" width="100%" alt="Windows. A live call with Sample Planner, with captions and call controls." /><br />
      <strong>Windows</strong>, in a live call
    </td>
    <td width="50%" align="center" valign="top">
      <img src="docs/images/readme/linux-chat-light.png" width="100%" alt="Linux. Sample captain's chat with a night walk plan and an invitation." /><br />
      <strong>Linux</strong>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <img src="docs/images/readme/mac-chat-dark.png" width="100%" alt="Placeholder for the Mac screenshot." /><br />
      <strong>macOS</strong>
    </td>
    <td width="50%" align="center" valign="top">
      <img src="docs/images/readme/conversation-1280-dark.png" width="100%" alt="Browser. Sample captain works on a plan for rain." /><br />
      <strong>Browser</strong>
    </td>
  </tr>
</table>

### A bot uses an Android phone

Asked about an alarm, **Sample captain** wants to open Clock on a paired phone. You approve it in the chat, and the phone asks
for its own yes the first time in each conversation.

<table>
  <tr>
    <td width="70%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/phone-ask-light.png" />
        <img src="docs/images/readme/phone-ask-dark.png" width="100%" alt="Sample captain asks to open Clock on Sample phone, with Deny and Approve once." />
      </picture>
    </td>
    <td width="30%" valign="top">
      <img src="docs/images/readme/phone-clock-dark.png" width="100%" alt="The phone after the bot opened Clock. Alarms at 8:30 and 9:00 are both off." />
    </td>
  </tr>
</table>

### A bot asks before it calls

**Sample scout** wants to call a visitor center. Nothing is dialed until you approve the number and task.

<table>
  <tr>
    <td width="74%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/phone-call-1280-light.png" />
        <img src="docs/images/readme/phone-call-1280-dark.png" width="100%" alt="Desktop view. A card shows the number, time limit, task and first sentence, with Deny and Approve once." />
      </picture>
    </td>
    <td width="26%" valign="top">
      <picture>
        <source media="(prefers-color-scheme: light)" srcset="docs/images/readme/phone-call-360-light.png" />
        <img src="docs/images/readme/phone-call-360-dark.png" width="100%" alt="Phone view. A card shows the number, time limit, task and first sentence, with Deny and Approve once." />
      </picture>
    </td>
  </tr>
</table>

### Chats, Crew and bot settings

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

This starts a temporary database, Python API, worker and local sample model. It captures each screen at 1280 and 360 pixels in light and dark mode, then removes the temporary stack. The call card uses a number reserved for fiction, and nothing is dialed.

The [capture guide](docs/images/readme/README.md) covers the phone, tablet and desktop pictures.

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

**Set up phone calls.** In **Connections → Phone**, add a phone provider and test its key. To call through your own Android phone instead, turn on SIM calling in the [companion](#android-companion). Then give a bot **Place a phone call**, **Check a phone call** and **Read a call transcript**. The [phone call guide](docs/phone-calls.md) covers both. Calls are off in the hosted preset.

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
        desktop["Windows, macOS and Linux"]
        mobile["Android, iPhone and iPad<br/>React Native"]
    end

    subgraph devices["Devices you pair"]
        companion["Android companion<br/>screen, folder, SIM calls"]
        computer["Your computer<br/>screen and folders"]
        extension["Browser extension"]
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
    phone["Phone provider<br/>optional"]

    web <--> api
    desktop <--> api
    mobile <--> api
    companion <-->|"Jobs and results"| api
    computer <--> api
    extension <--> api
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
    engine --> phone
```

When you send a message, the API records it and queues a run. A worker loads the bot’s instructions and grants, calls the model through the [agent runtime](backend/drover/agents), and checks tool calls. The client follows the event stream and can resume from its last event after a disconnect.

Follow a message through the [run lifecycle](docs/architecture/03-run-lifecycle.md) or browse the [architecture index](docs/architecture/README.md) and [decision records](docs/adr/README.md).

## Roadmap

The [roadmap](ROADMAP.md) describes the goals. Find current work by area in [capabilities](docs/capabilities.md). Each issue holds its acceptance criteria and status.

## Contributing

Bug reports and fixes help the most right now. Pick an issue whose acceptance criteria you can meet and open one pull request for it. The [good first issues](docs/roadmap.md#good-first-issues) are a good place to start.

Read the project guides before you write code.

- [AGENTS.md](AGENTS.md), the rules you can't see in the code: tenancy, permissions, secrets.
- [CODE_STYLE.md](CODE_STYLE.md), the Python and TypeScript style guide.
- [DESIGN.md](DESIGN.md) for any change someone will see.

See [docs/architecture](docs/architecture/README.md) for the design and [docs/adr](docs/adr/README.md) for the decisions behind it. Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).

## License

Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
