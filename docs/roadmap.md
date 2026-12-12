# DroverHand roadmap

Written 2026-11-23 against `main` at `73f2d528`.

This file is the plan from where DroverHand is today to a mature product. [`ROADMAP.md`](../ROADMAP.md) names the phases. This file breaks the road into milestones small enough to finish in days, and links every piece of work to its issue. It holds no status: an issue is the source of truth for its own state.

- Planned and ready work carries the [`roadmap` label](https://github.com/Forrest-Technologies/droverhand/issues?q=label%3Aroadmap). The label means the issue has all seven sections listed under [How work flows](#how-work-flows).
- Each milestone below is a [GitHub milestone](https://github.com/Forrest-Technologies/droverhand/milestones).
- Interface designs are in [`docs/ux`](ux/README.md). Wording follows the [copy guide](ux/copy-guide.md).

## The bar

DroverHand should be a mature product: fully featured, its gaps filled, and calm to use.

- **Complete.** Everything a person expects from a platform for running their own bots is there from the first day: chat, tools, memory, files, schedules, delegation, sandboxes, and apps for every device.
- **Yours to shape.** Enough can be changed that a person feels real control: providers, tools, rules, themes, what the interface shows and what it leaves out.
- **Open.** Apache 2.0, the whole stack.
- **Secure by default, never limited without a reason.** Defaults are strict where a mistake costs something. Every limit is a setting someone can read and, where it is safe, change.
- **Extensible.** A new model provider, tool, sandbox or agent runtime is one adapter behind an interface DroverHand owns.
- **Current.** New tools and protocols are brought in as they appear.
- **Calm.** The interface shows the work and stays out of the way. No element sits in a conversation when a quieter place would serve. Words are plain.

## Where DroverHand is today

Checked against the code on the trunk, not against older documents.

| Area | On the trunk |
| --- | --- |
| Server | One .NET server with PostgreSQL. A run is a durable job with a stored event log. Clients resume a stream where it stopped. One `docker compose up` deploys it, with an optional HTTPS proxy |
| Bots | A hierarchy of bots, each with instructions, a model, tool grants and either its seeded character or a clean square picture uploaded or generated in the editor, with an optional animated look made from that picture. Delegation to the bots beneath, with depth, run and cost limits. A completed, failed or stopped handoff writes one bounded note to the target bot's main conversation for the same person, without starting a run or duplicating the delegated conversation. The note is quoted reference data for later runs, reaches the memory provider with the next completed run in that chat, and the asking card opens the target chat at it. The message API accepts bot mentions that run the recipient with its own grants and recent quoted context, return the answer through the handoff card, and write the recipient's main-chat note. The sender must be able to start a conversation with that bot. Composer suggestions and chips are the separate client slice of #1237. Tokens cap each run; the hosted preset caps each run at 50 model calls and each delegation tree at 50 runs. Self-hosted has no default model-call or delegation-tree run cap, but a run with no model-call limit stops after 200 calls that reported no token use, a bound an operator may raise or remove. Operators may set limits, and spaces and bots may only lower them. A stopped run or refused handoff names the limit with used against cap and links editors straight to the bot's Limits settings. Rules at four points of a run. A sentence asks a person only for the tool calls it applies to, or when it is unsure or the check fails; other calls run and the row records the clear. A rule that was removed can be put back with Undo. A conversation a bot works in for another bot refuses writes from people: posting, editing, regenerating, showing a version and retrying are refused. Routines on a schedule. Memory notes and an initiative game plan per person. The person controls initiative level, sources, quiet hours, brief time, and daily cost or token budget, while an owner or admin can turn it off for one bot. Planning passes start from a change or a brief time, never a blind timer: a check in code compares the person's conversations, plan, and marked change feeds, and a pass runs as the person in a hidden conversation, at most once in 30 minutes, within their level, daily budget, and pause for today. A bot reaches out first in the person's main conversation: a morning brief at their brief time, heads-ups and ready drafts, each marked "On its own", with a push, held through quiet hours and until a later time, never sent twice in a week, and not raised again after the person puts it down. A draft is the existing approval card, so nothing goes out without a tap. This replaces the fixed morning brief of #496. An optional memory provider supports recall, a post-run conversation feed, and durable forget retries. Projects with shared files. A bot saved as a file and imported, paused, after its instructions are read. Extensions as one file of data that adds a tool server, themes, rules and its own settings for a space to pick up, and applies nothing by itself |
| Conversations | Streaming replies with tool activity, edit and regenerate, side chats, a running summary, search across conversations, export as Markdown or JSON, attachments, document reading, safe previews. A target bot's main conversation draws a completed handoff as a compact card with a two-line task preview, the outcome, an expandable answer, and a link to the handoff conversation. A client that does not know the part shows the note's plain text instead of an empty row. One bot turn now reads as one unit with a compact ledger of its work, with one row for each piece of work that opens to the call. The status line keeps the latest finished reply's token counts even for card or tool-only replies, and leaves out cost when no price is known. A theme sets colors, type, density, shape and motion, including the corners, the yard, the live states and the characters. Every theme is checked at build time for contrast, hues, bounds, touch targets and ink. Large pictures get a static preview of at most 480 pixels on the long edge and the original can still be downloaded. Pictures can be pasted and files dropped anywhere on a conversation, with one sentence when one cannot be taken. The first 100 files are taken, and a pasted picture is bounded to 64 MiB and 32 million pixels. A completed reply holding raw tool-call protocol markup, whole or cut off before its closing tags, shows as an unusable tool request in the conversation and in a handoff card's answer, with the original response behind a closed disclosure for inspection, copy, export and activity and Try again where the reply can be written again. The conversation can show validated cards within policy ceilings, draw the stored card and send the words of a person's answer from it (#880, #924). The card's question stays quoted above the answer live and after reload, and a reachable quote opens the card. Reply in the message menu puts a quote above the message field and the sent reply, keeps its snapshot after reload or source deletion, and gives it to the bot as quoted reference text. Approving one of several waiting tool requests keeps the reader's place in the conversation and moves the focus to the card that answered instead of to a composer control. When a person's own message can be kept as a rule, DroverHand shows a card under that message. Yes adds it and No leaves it, and the card becomes one line, Rule added or Rule not added, preserving the scroll position through native focus changes and keeping the decision when a cached message is redrawn (#1026, #1339) |
| Code and output | Code, JSON, tables, differences, logs and bytes in a conversation are drawn from what they hold. Lines can wrap, and a block can open full screen. Past 400 lines or 64 KiB only the start is drawn until a person asks for the rest; a table past 400 rows gets a button for the rest |
| Tools | MCP tool servers with no auth, a header or a sign-in. Built-in tools for time, inline conversation cards (including board snapshots for live or refreshing asks and inline cards during live voice calls), web pages, web search, memory, images, delegation and the crew, plus outbound phone calls with provider-scoped status and transcript reads, synced per space on upgrade when the built-in catalog version changes |
| Sandboxes | Optional, turned on with one sandbox service key in `.env` and a restart; the status page names the setting when none is set. A sandbox runs commands, handles files, shows a screen a bot can use, and a person can watch and take over. A finger or a mouse can press, move and release a pointer, drag a window, right-click with a long press, and scroll with two fingers. Held buttons are let go after 10 seconds idle or 60 seconds in all, more than eight waiting touches are turned away, and input is bounded per person and space. Uploads use a writable directory in the image; a failed write answers 503 with `storage_unavailable` |
| Models | A person picks a named provider and pastes a key, signs in where the provider offers it, or points at any server that speaks the chat completions API. A stored catalog of each connection's models. Stored fallback lists. Streamed providers keep the final cumulative token totals for each call. Usage and cost per run and per bot. One model picker, in the conversation footer and in the bot editor, lists every model the person may use on every connection with favorites, a rail of connections, instant search and the reasoning effort and web search each model takes |
| Clients | One client codebase. Every work screen starts with one header that names the screen, takes one step back and holds its icon actions. Going back names where it goes: Back to conversations or Back to bots. A thing that is gone reads as not found, as in Bot not found or Conversation not found. Setup and empty states say the next step in plain words, as in Create your first bot, A bot needs a model and Choose a bot. Conversations, search, usage and memory name what they show, as in Search messages and Loading usage. Pressable controls take their smallest height from the device's pointer: 44 px for a finger, 32 px for a mouse. A screen shows at most one primary action at rest. Lists of projects and bots draw each item with a card that opens on tap, click, Enter or Space. Extensions use the same card frame, with what they offer and their actions in words beneath it. Model and tool connections use the same card with their actions in a More menu; their add forms open in a sheet from the header, replacing a key or a header opens a dialog, and Extensions has one import button. Projects read first and open a sheet to change their name and instructions; a new project is made from a dialog. Theme, mode and accent choices apply at once, stay available offline and follow a signed-in person's account across devices. The browser build ships with the server, and an Android preview is released. A share opened on a cold start of Android reaches the share screen and is cleared when a session or a server changes. Desktop builds for Linux, Windows and macOS and an iOS simulator build pass checks on every pull request, and none of them is released yet |
| People | Password sign-in, a setup code for the first account, device sessions. Each person has their own space. Roles exist (owner, admin, member), and there is no way yet to invite a second person |
| Security | Row-level security in PostgreSQL enforces isolation between spaces and people. Grants are checked at call time and narrow down the hierarchy. Secrets are encrypted with a key ring and never returned. A deployment policy sets every limit, and limits only narrow. Containers run read-only with capabilities dropped. Every pull request runs code scanning, secret scanning, dependency and license checks |
| Documentation | `README.md`, `AGENTS.md`, `CODE_STYLE.md`, `DESIGN.md`, nineteen architecture files, eighteen decision records, and guides for self-hosting, desktop installers and the Android preview |

## Gaps between the bar and today

| Goal | Gap | Milestones |
| --- | --- | --- |
| Complete | Upload failures now say why, a cold-start share reaches the share screen, and a share keeps what it can read. A deployment still has to mount a persistent upload volume and keep it writable | 01 |
| Complete | Some screens stop with no next step, and typed work can be lost | 03 |
| Complete | Runs can hang, ignore Stop, or fail with no useful reason | 04 |
| Complete | No desktop or iOS release. No app update notice | 08 |
| Complete | No shared spaces in practice: nobody can be invited | 09 |
| Complete | A room is recorded as the lead bot's conversation with a cap on bot replies between a person's messages (ADR 0019), but no room view is built. Searchable text and a bounded finder are in place without a find control. Message actions, voice and offline reading are open | 13, 18, 19, 20 |
| Yours to shape | Ten built-in themes have dark, light and black modes, accents and account-wide sync. Backgrounds are chosen per device. No shortcuts list or command palette | 12, 14 |
| Secure | Known defects in sandbox network rules, sessions, logs and outbound calls | 02 |
| Secure | No single page that says what is protected and how it is proven. No proof of who may call each route | 02 |
| Secure | Password only. No identity provider, no second step, no readable audit log | 09 |
| Secure | No spend ceiling that holds under concurrent runs. No retention schedule. No metrics | 11 |
| Extensible | Adding a model provider means editing the server wiring and every client. One agent runtime, with no way to add another | 07 |
| Extensible | One sandbox provider, and a conformance suite that assumes it | 10, 16 |
| Current | No job that warns when an upstream prerelease breaks the build | 11 |
| Calm | Usage and timing shown under every reply. A card for every tool call. Some interface text is cute or roundabout | 12 |
| Easy to start | Setup refuses common server addresses. No contributor guide. No backup command | 05 |

## How work flows

1. **Every issue has acceptance criteria and named tests.** An issue that carries the `roadmap` label has seven sections: Problem, Scope, Out of scope, Acceptance criteria, Test cases, Security notes, Dependencies. "Test cases" names at least one concrete test that fails before the change and passes after it. A change is done when those tests pass.
2. **At most two review rounds per pull request.** After the second round, only a security hole or a break of existing behavior on `main` blocks the merge.
3. **Follow-ups become new issues.** Anything found outside the issue's named tests that cannot be fixed inside the two rounds is filed as a new issue, with its own acceptance criteria and its own named test. It never becomes a third round.

One issue, one branch, one pull request, as `AGENTS.md` section 14 says. An interface change is built from its spec in `docs/ux`, and its pull request carries screenshots of each state.

## Order

Milestones 01 to 05 make DroverHand dependable: uploads, security, no dead ends, runs that behave, and a clean first hour. They come before new features.

Milestones 07 and 08 start at the same time as 01. They touch other code and need other skills: provider and runtime interfaces, and release signing.

Milestone 06 lands work that is already written and reviewed. It follows 05.

Milestones 09 to 12 fill the largest gaps: people, sandboxes, operations, and a calm conversation.

Milestones 13 to 20 complete the product. Their issues are assigned and carry the `roadmap` label with the seven sections.

## Milestones


### 01 Uploads and Android basics

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/1)

**Goal.** A file of any size uploads from any client and continues after a dropped connection. Sharing and pasting on Android stop losing files. The checks that guard these stop failing at random.

**Issues.**

- #376 test: install the Android APK on a real device and run the device checklist
- #814 fix: on Android one unreadable item drops a whole share silently, and shared files are copied with no size bound
- #821 feat: chunked, resumable uploads end to end, with no total size needed up front
- #834 fix: Android share staging deletes or leaks files when receives overlap or a copy fails
- #835 fix: a pending Android share can outlive the identity or draft it was received for
- #836 fix: bound the memory a pasted picture can hold, and keep a paste error on its own conversation
- #839 test: the MCP session re-open conformance test can fail on a stale pooled connection after a server restart
- #840 test: the Android safe-area check sometimes finds no dark rows at the bottom of the screen
- #841 fix: pushing an Android preview tag starts the desktop release workflow and fails its version check (pull request #842 is open)
- #844 feat: an attachment shows how far its upload is, and can be retried or cancelled
- [#953](https://github.com/Forrest-Technologies/droverhand/issues/953) Android notifications show reply previews,
  group conversations, and keep quick reply. Lock screen text starts off.

**Interface specs.** [uploads.md](ux/uploads.md)

**Exit criteria.**

- A file at the server's size limit uploads from the Android app over a connection that drops twice, and arrives whole.
- Every named test in #821 passes, and the manual Android proof run is linked.
- The Android job and the tool server conformance test pass 20 runs in a row.
- The Android device checklist has one recorded run with an issue for each failed row.

### 02 Security holds

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/2)

**Goal.** The security defects known on `main` are closed, the threat model is written down with the test behind each control, and one table proves who may call every route.

**Issues.**

- #456 fix: closing another space's idle tool session runs inside someone else's tool call
- #460 fix: signed-out requests to health and setup scan all runs and write an audit row each
- #462 fix: reading an uploaded document has no time limit, no concurrency cap, and loads whole Office parts
- #463 fix: one person can use up the server-wide HTML preview grants
- #465 fix: model provider clients follow redirects and share one cookie jar across spaces
- #466 fix: device session refresh shares the sign-in rate bucket, and refresh tokens are never rotated out
- #467 fix: one request type prints its secret when logged, and tool, search, push and model failures are logged whole
- #512 docs: say what DroverHand encrypts at rest, and keep search indexes under the same row-level security as messages
- #632 fix: a network restriction can silently fail to apply when more than one server process runs
- #656 fix: a sandbox with its network off or limited may still reach out over IPv6
- #808 Select a writable container key ring while preserving existing keys on upgrade
- #824 fix: coordinate a screen handback with the display it hands back (follow-up to #797)
- #829 fix: authorize sandbox power controls inside the broker's dispatch
- #845 docs: a threat model that names the test behind every control
- #846 test: one table proves who may call every route

**Exit criteria.**

- Every issue in the milestone is closed with its named test in CI.
- `docs/security/threat-model.md` is on `main` and every test it names exists.
- `RouteAccessTests` is green and a route without a manifest line fails the build.
- No open issue describes a way to read another space's data or to leave a sandbox's network rule.

### 03 No dead ends

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/3)

**Goal.** No screen crashes, loses what a person typed, or stops with no next step.

**Issues.**

- #554 feat: drafts and unsent attachments survive switching bot, going back, and restarting
- #555 fix: a conversation that fails to load says "Nothing said yet" and cannot be retried
- #556 fix: "Reload the page" is a dead end: recover a lost reply stream in place, and unlock approval cards
- #557 fix: an edit to an earlier message is lost when sending it fails
- #558 fix: Enter sends a half-composed message, and a phone or tablet with a keyboard cannot send from it
- #560 fix: a streaming reply is rebuilt on every update, losing selection, focus and scroll, and slowing long replies
- #562 fix: an ended session shows errors with no way to sign in, and a refused signal stream is never retried
- #563 fix: toasts lose focus on every change, errors pile up forever, and they can cover the composer on a phone
- #569 fix: every screen survives opening while the server is unreachable, and a test keeps it that way
- #570 fix: New bot and setup can pick a failed model connection
- #572 fix: the bot and extension editors lose unsaved work without asking
- #575 fix: a bot rule is removed on one press with no way back
- #576 fix: Use another server forgets the server on one tap
- #752 Native client: hide the composer on a delegation conversation
- #875 fix: a disabled conversation field has no accessible description

**Interface specs.** [recovery-states.md](ux/recovery-states.md)

**Exit criteria.**

- With the server stopped, every screen opens to a failed state with a working Try again.
- A reply lost mid-stream stays on screen and is recovered with one press.
- A draft, an unsaved bot and a half-written rule each survive leaving and coming back.
- A conversation that could not be read tells assistive technology when its disabled message field will be available, and stops saying so after a successful retry.
- Every state in `recovery-states.md` exists with its exact words.

### 04 Runs you can trust

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/4)

**Goal.** A run ends, stops when told, says why it failed, and counts what it used.

**Issues.**

- #434 fix: a failure before the agent starts blocks the conversation, then fails as "interrupted 3 times"
- #435 fix: posting into a delegation conversation starts a second run inside a child's conversation (pull request #753 is open)
- #436 fix: a reply naming an unknown tool before a writing tool can hang a run that Stop cannot end
- #437 fix: a model reply that goes quiet mid-stream never ends, and a slow model is cut off at 100 seconds
- #438 fix: a failed model call says what went wrong, and a model's refusal reads as its reply
- #439 fix: usage is lost when a streamed call fails or is cancelled, and when two tools call a model at once
- #440 fix: a stream on a dead connection reconnects by itself, and a slow upload or a timeout reads as a sentence
- #442 fix: delegated work stays "waiting" after Stop until reload, and a run's end is announced before it is saved
- #444 fix: a tool call cut off by Stop stays "running", and a tool that times out fails the whole run
- #447 fix: removing a bot and keeping its children drops its rules from them (pull request #770 is open)
- #448 fix: pausing a bot leaves the bots beneath it running and does not stop runs in progress
- #451 fix: push retries are lost on restart, refused credentials retry forever, and one bad request removes a device
- #452 fix: the bundled notification server cannot be used, and the docs say push is not built
- #457 fix: when two tools' names clash after cleaning, one disappears without a word (pull request #767 is open)

**Interface specs.** [recovery-states.md](ux/recovery-states.md)

**Exit criteria.**

- Stop ends every run in the engine's conformance and regression tests, with no tool call left running.
- A failed model call shows one of the fixed sentences, never a raw provider message.
- Usage is recorded for every call, including a cancelled or failed stream.
- Pausing a bot stops the bots beneath it and their runs in progress.

### 05 First hour

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/5)

**Goal.** A new self-hoster gets from `git clone` to a first conversation, and a new contributor from clone to a first pull request, without help.

**Issues.**

- #17 Step 16. docs: daily-driver pass, self-hosting guide, and v0.1.0
- #43 fix: four tests depend on the machine they run on (pull request #744 is open)
- #52 feat: change a model connection's address and remove a model connection
- #454 fix: a compatible model connection says Connected for a wrong address, and four smaller adapter defects
- #474 feat: backup and restore are two tested commands, and restarting the server never costs a run an attempt
- #476 feat: password reset and registration codes arrive by email once an operator sets up SMTP
- #477 feat: operator commands: list people, disable an account, make someone an owner
- #479 docs: the architecture documents, AGENTS.md and the roadmap describe what the code does today
- #583 feat: create an account on a server with open registration
- #584 feat: change your password, and use a reset code from the operator
- #592 feat: connecting to a server takes what you type, finds a server on this computer, and says what went wrong
- #627 fix: on a Mac the browser tests cannot find Chrome, and a missing PostgreSQL fails every test with no reason (pull request #745 is open)
- #662 docs: turning sandboxes on takes one line, the guide says which, and the status page names what is missing (pull request #742 is open)
- #847 docs: CONTRIBUTING.md takes a new contributor from clone to a first pull request
- #848 chore: the Task issue form asks for named tests and security notes

**Interface specs.** [first-run.md](ux/first-run.md), [providers.md](ux/providers.md)

**Exit criteria.**

- On a clean machine the README and the self-hosting guide lead to a working server with a backup that restores.
- The desktop app connects to a server on the same computer with one press.
- A person can create an account on an open server, change a password, and use a reset code.
- `CONTRIBUTING.md` works top to bottom on Linux and macOS.
- Version 0.1.0 is tagged.

### 06 Open stacks land

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/6)

**Goal.** Reviewed work that waits in open pull requests reaches `main`: code and output blocks, the turn ledger, icon buttons, the first layer of find in a conversation, and the theme base.

**Issues.**

- #421 docs: design a family of themes beyond one look, with seven named themes (pull request #786 is open)
- #422 feat: themes as data, applied at run time for every token group (pull request #787 is open)
- #423 test: accessibility gates that every theme must pass (pull request #794 is open)
- #424 feat: choose and preview a theme on an Appearance page (pull request #791 is open)
- #678 feat: one bot turn, one compact ledger of work (pull request #734 is open)
- #680 feat: full-screen view for a code or output block (pull request #696 is open)
- #682 feat: icon button sweep in the native client (pull request #735 is open)
- #697 feat: search layer 1.1, MarkdownText, FindableText and TextFinder (pull request #751 is open)
- #720 docs: rooms, an ADR and the architecture sections (pull request #748 is open)
- #728 build: bundle an open color emoji font under SIL OFL 1.1 with its license file (pull request #750 is open)

**Exit criteria.**

- Each listed pull request is merged or closed with a reason.
- No open pull request older than this milestone targets the integration branch.

### 07 Provider plugins

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/7)

**Goal.** A model provider, an agent runtime or a memory service is added as one adapter project with one registration, and a conformance suite proves it keeps DroverHand's rules.

**Starts now.** This milestone does not wait for the ones before it. It shares no code with them.

**Issues.**

- #482 test: the test doubles pass the same conformance suites as the real adapters
- #483 test: live provider tests run weekly and report when they break
- #527 feat: an Anthropic model adapter: tool use, thinking, prompt caching, PDF input
- #528 feat: an OpenAI adapter on the Responses API
- #529 feat: a Google Gemini model adapter
- #530 fix: Azure OpenAI cannot be connected by pasting its endpoint and key
- #531 feat: a model's abilities, context size and price are read from the server, and an admin fills in the rest
- #534 feat: an embeddings interface and a compatible-endpoint adapter
- #849 feat: one registration makes a model provider kind available to the server and every client (good first issue)
- #850 feat: Connect a model offers every provider kind the server has, with that kind's own fields
- #851 docs: a provider author's guide and a sample adapter that passes the conformance suite (good first issue)
- #852 decide: agent runtimes as providers, and what an external agent may do
- #853 feat: a bot can be run by a registered agent runtime, proven by a conformance suite
- #854 feat: a first external agent SDK as an agent runtime (good first issue)
- #855 feat: choose what runs a bot in the bot editor

**Memory service, first in this milestone (owner, 2026-11-27).** A bot learns about its person from their private conversations through a memory service, with Honcho as the first one. Lanes take these three, in order, before the rest of this milestone.

- #1052 feat: a memory service learns about a bot's person from their conversations, through a provider seam with a conformance suite
- #1053 feat: Honcho as the first memory service
- #1054 feat: turn the memory service on or off per bot, and see whether it is working

**Interface specs.** [providers.md](ux/providers.md)

**Exit criteria.**

- A provider can be added by following `docs/providers.md` alone, and the sample adapter passes the suite in CI.
- The client names no provider. It draws its forms from what the server offers.
- Three more model adapters pass the conformance suite.
- The decision record for agent runtimes is approved, and one external agent SDK runs a bot under the tool gate.
- A bot with memory on is given what a configured Honcho server learned about its person, and a conformance suite proves one person's memory never reaches another person or another bot.

### 08 Apple apps

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/8)

**Goal.** A signed, notarized macOS app and a signed iOS build come out of a release tag.

**Starts now.** This milestone does not wait for the ones before it. It shares no code with them.

**Issues.**

- #513 feat: a server says which app versions it supports, and an old app is told to update
- #611 build: install and launch each desktop package before a release is published
- #612 feat: the Android app says when a newer version is out
- #613 build: desktop packages for both processor families on Windows, macOS and Linux
- #614 fix: the installed desktop app has no icon of its own on macOS or in Windows notifications
- #617 feat: on iOS a person can save and share a file, come back from a tool sign-in, and send a file into DroverHand
- #619 test: the version in About matches the release that was installed
- #856 build: the first signed and notarized macOS release from a tag (good first issue)
- #857 build: a signed iOS build from a release tag, delivered to testers (good first issue)
- #858 feat: the push relay for the iOS app, server side
- #859 test: run the iOS app on a real device against a written checklist

**Interface specs.** [app-updates-and-ios.md](ux/app-updates-and-ios.md)

**Exit criteria.**

- A release tag yields a macOS package that Gatekeeper accepts on a clean Mac.
- A release tag yields an iOS build a tester can install on a phone.
- The iOS device checklist has one recorded run.
- An app too old for its server says so and offers the update.

### 09 People and spaces

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/9)

**Goal.** An owner invites people, sets roles and removes them. A person signs in through an identity provider or with a second step. Owners and admins can read who changed what.

**Issues.**

- #55 chore: follow-ups from the second review of #54 (queue, steer, approvals)
- #469 feat: account events leave a trace, and changes to model connections, memory and runs are audited
- #517 feat: invite people to a space, set their role, remove them, and leave
- #518 feat: a Members screen in the native client
- #523 feat: change your name, email and time zone
- #524 feat: sign in through an identity provider (OpenID Connect)
- #590 feat: read the audit log of a space, filter it, and export it
- #591 feat: switch between the spaces you belong to
- #860 feat: a second step at sign-in with an authenticator app, and recovery codes

**Interface specs.** [members-and-spaces.md](ux/members-and-spaces.md), [sign-in.md](ux/sign-in.md), [audit-log.md](ux/audit-log.md)

**Exit criteria.**

- Two people share a space, and removing one ends their access on every route and stream at once.
- Sign-in through one identity provider works in the browser and in a device app.
- A second step at sign-in can be turned on, used, and recovered from with a code.
- The audit log shows membership, bot, tool and rule changes, and exports them.

### 10 Sandbox foundations

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/10)

**Goal.** A sandbox reports its true state, stops when told, and survives a policy change, behind a provider interface a second provider can pass.

**Issues.**

- #628 fix: a long command makes a running sandbox read as paused and hides its screen
- #629 fix: a cancelled or failed command keeps the sandbox running for its full time limit and leaves no record
- #631 fix: changing a bot's sandbox policy strands its sandbox at the provider
- #633 feat: DroverHand checks its sandboxes against the provider: orphans removed, lost ones marked, unused ones retired
- #634 fix: the status page hides a rejected sandbox key and sandboxes the provider will not remove
- #637 fix: the native client cuts sandbox requests at 100 seconds though commands may run five minutes
- #638 fix: a bot's long command blocks a person's clicks, typing and commands for its whole length
- #639 feat: sandbox power controls that hold: Pause stays paused, Restart keeps files, Reset never ends with nothing
- #645 fix: one click on a sandbox screen costs about six provider round trips instead of one
- #646 fix: stopping or timing out a sandbox command leaves its child processes running
- #647 test: the sandbox conformance suite covers what the engine relies on and stops assuming HTTP
- #648 feat: a sandbox provider says what it can do, and the editor, the tools and the status go by it
- #649 feat: an optional setting names the sandbox provider, and a bot left on an old provider gets a new sandbox

**Exit criteria.**

- Every sandbox defect in the milestone is closed with its named test.
- The sandbox conformance suite covers network rules, stop behavior and file bounds, and does not assume one transport.
- DroverHand finds and removes a sandbox it no longer tracks.

### 11 Operate it

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/11)

**Goal.** An operator can cap spend, keep and purge data on a schedule, and watch the server with metrics.

**Issues.**

- #203 feat: a model with no known price cannot run past a server's cost limits
- #343 Enforce durable turn, handoff and timeout limits at deployment and bot level
- #344 Reserve model spend before dispatch and cap cumulative spend per space
- #468 chore: remove stored bytes with no row, explain the preview address error, and name unenforced hosted rules
- #470 feat: expired rows are purged on a schedule, with retention for audit rows, sessions, runs and events
- #471 feat: metrics and trace export for operators
- #472 fix: a failing background loop cannot be diagnosed, and bad run settings start a server that does nothing
- #538 feat: usage by person, by model and by day, for any range, with export
- #861 build: a weekly job builds against the newest upstream prereleases and opens an issue when it breaks

**Exit criteria.**

- A space cannot spend past its ceiling, including with concurrent runs and unpriced models.
- Expired rows are purged on a schedule with a stated retention for each kind.
- Metrics and traces export to an endpoint the operator sets, with no message content in them.
- A weekly job reports when an upstream prerelease breaks the build.

### 12 Calm conversation

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/12)

**Goal.** The conversation holds what was said and what needs an answer. Usage, timing and the model's name sit in one quiet line above the message field, and a person can turn it off. Interface text is plain words.

**Issues.**

- #582 fix: interface text that names a browser, a page or the retired web app inside a device app
- #594 feat: the conversation shows which model is answering, how long a run has taken and what step it is on
- #598 feat: messages carry their time, with day separators
- #600 feat: one short Settings screen: your name, password, where you are signed in, appearance and notifications
- #862 feat: what a reply used moves out of the conversation to a status line above the message field
- #863 feat: choose how much of a bot's work shows in the conversation
- #864 fix: plain words in setup, models, bots, tools and extensions
- #865 fix: plain words in conversations, search, usage and memory
- #866 test: interface text that breaks the copy guide fails the build
- #891 fix: plain words for going back, things not found, projects, tools and extensions

**Interface specs.** [conversation-display.md](ux/conversation-display.md), [copy-guide.md](ux/copy-guide.md)

**Exit criteria.**

- No model name, token count, cost or elapsed time is drawn between or under messages.
- Every display extra has a default and a switch in Settings, as its spec states.
- Every string the copy audit listed is replaced, and the copy rule test is green.
- A long tool-heavy reply reads as one line and its text by default.

### 13 Conversation tools

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/13) · 41 issues

**Goal.** Act on a message, find anything said in one or every conversation, and manage conversations, with the remaining interface defects fixed. Code, output and everything else the app shows look and act the same wherever they appear.

**Issues.**

- #361 feat: emoji reactions both ways, as bot events with safe approve, cancel and per-bot commands
- #1275 feat: reaction bar in the message menu, stored reactions, chips under a message and a sync signal
- #362 feat: message actions: copy, quote reply, edit earlier messages, another model, send again, side chat
- #561 feat: jump to latest, and a sign that the reply continued below
- #564 fix: links too small to tap, number fields that open a text keyboard, and reduced motion read only at startup
- #565 fix: blank frames for unreadable pictures, Copied when nothing was copied, and tables flat to a screen reader
- #566 feat: the app reopens where you left it, and Back and Forward work on desktop
- #567 feat: read long conversations in pages, and open Conversations with one request instead of one per bot
- #568 fix: the top bar runs out of room between 560 and 720 px and at large text
- #571 fix: on Windows the time zone silently becomes UTC
- #573 fix: stale answers and races in Models, Tools, Usage and sign-in
- #574 fix: one failed secondary request hides a whole loaded bot
- #578 fix: members are offered actions they cannot do, and empty states lead into the setup wizard
- #579 fix: Models, Tools and Status lose keyboard focus on every action, and their forms ignore Enter and Escape
- #580 fix: the bot removal dialog and the usage table clip at 360 px
- #585 feat: rename, archive and delete a conversation
- #587 feat: send a message after the current run, take back one that is waiting, and say why you denied a tool call
- #593 feat: slash commands in the composer
- #595 feat: code blocks with highlighting, wrap, collapse and save; tables that wrap and copy; math
- #596 feat: enlarge and save a picture, and sources marked where a reply uses them
- #698 feat: search layer 1.2, ConversationFindViewModel
- #699 feat: search layer 1.3, highlights and the ring on MarkdownView, CodeBlock and ChatEntry
- #700 feat: search layer 1.4, FindBar, shortcuts and landing on a match
- #701 feat: search layer 1.5, browser shortcut capture
- #702 docs: search layer 1.6, find fixture, bench page, measurements
- #703 feat: search layer 2.1, search server filters, removed bots, delegation routes and scope
- #704 feat: search layer 2.2, global search view model
- #705 feat: search layer 2.3, grouped results, filters and opening a result with find filled in
- #706 feat: search layer 3.1, the search_entries table, policies, GIN index, triggers and backfill
- #707 feat: search layer 3.2, sys.search_entry_ids, manifest, audit row and plan-shape test
- #708 feat: search layer 3.3, the search service on the function with read-back under row-level security
- #709 feat: recent searches on the server, the table and endpoints
- #710 feat: recent searches in the native client
- #711 feat: project names and project files in search results, server
- #712 feat: project names and project files in search results, native client
- #713 docs: search layer 3.8, server bench, numbers and docs 02, 04 and 18
- #931 feat: pure helpers for pretty display: terminal text, whole commands, a JSON outline, line differences, middle cuts and link hosts
- #932 feat: one block for machine text everywhere: Activity, the sandbox page, text files, failure reports and Try it
- #933 feat: folding JSON in every block that holds it
- #934 feat: before and after as one difference, and what a tool accepts, in Tool connections and conversation cards
- #935 feat: long values cut the same way everywhere, Show all and Show less for long text, and text a bot or machine wrote can be selected
- #936 feat: the machine face used by one rule, a field for identifiers, and a link that shows its real host

**Interface specs.** [pretty-display.md](ux/pretty-display.md): build #595's first layer, then #931, #932, #933 and #934, then #935 and #936.

### 14 Make it yours

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/14) · 21 issues

**Goal.** Make the app yours with more themes, a theme editor, shortcuts, a command palette, notification choices and starting-point bots.

**Issues.**

- #26 ui: bot characters and the DroverHand mark
- #404 feat: store a bot's chosen head, visor, top, mark, tilt and color
- #405 feat: pick a bot's look part by part in the native client
- #1291 fix: discover image models across connections and choose a generated look model in place
- #425 feat: Signal Room, Paper Ledger and Workbench themes
- #426 feat: Blueprint, Quiet Hours and Foundry themes
- #514 feat: the first bot greets a new owner and offers things to set up, at no model cost
- #515 feat: starting-point bots to pick from when making a bot
- #597 feat: the app follows the device's text size
- #599 feat: choose which notifications you get, and quiet hours
- #603 feat: keyboard shortcuts across the app, with a list of them
- #604 feat: a command palette to jump to any bot, conversation, screen or action
- #777 feat: a Focus view that shows only the conversation, beside today's Workspace view
- #778 feat: a theme file format for people's own themes, and one checker the app and server share
- #779 feat: keep a person's own themes on the server, validated, with limits
- #780 feat: save a theme as a file and open one someone sent, checked before it is kept
- #781 feat: make a theme from a preset, with live preview and accessibility checks as you go
- #782 feat: themes a space offers its members, and a space default
- #783 feat: code, output, cards and previews follow the theme through a blocks token group
- #784 docs: theme file reference and schema for people who write themes by hand
- #788 feat: professional presets: Slate, Linen and Graphite, restrained looks people can pick
- #908 feat: save a person's theme, mode and accent on their account across devices

### 15 Tools and reach

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/15) · 34 issues

**Goal.** Give a bot more built-in tools, let a bot answer with cards a person can press, read files and cards from tool servers, and let a person use DroverHand from other programs with an access token.

**Issues.**

- #62 chore: MCP follow-ups from the second review of #57, and what #14 still needs
- #455 fix: the image tool can never find an image model
- #458 fix: a legacy tool session is cut off by a size limit meant for one answer, and five smaller tool defects
- #459 fix: broken tool-call JSON ends a run, model lists go stale, and a lost refresh race forces a new tool sign-in
- #14 Step 13. feat: MCP connections for all auth styles, both protocol generations, with approval
- #489 feat: connect an OpenAPI description and its operations become tools
- #490 feat: a bot proposes adding a tool server, on a card a person connects with one press
- #488 feat: a catalog of ready tool servers to connect in one step, and a card a bot shows to ask for one
- #491 feat: a bot sends email over SMTP, asking a person first when the recipient is outside its space
- #509 feat: use DroverHand from other programs: personal access tokens, and DroverHand as a tool server
- #511 feat: a bot with many tools is sent a short list and looks up the rest
- #516 feat: a bot draws a chart from data
- #539 fix: pictures, audio and files from a tool server are dropped, and so is text beside a structured answer
- #510 feat: a tool's answer can be an interactive card in the conversation
- #540 feat: read-only tools of a trusted tool server run as reads, and an admin can mark any server tool as a read
- #541 feat: tool server resources and prompts, as things a bot can read and a person can pick
- #542 feat: change a tool connection's address, name and client details
- #544 feat: a bot asks the person a question, with choices or free text, and waits for the answer
- #545 feat: a bot reads earlier messages of its conversation and searches it
- #546 feat: a bot sends the person a notification
- #548 feat: web tools: a request with any method, headers and a body, download a file, and read a PDF by address
- #549 feat: a bot lists and re-reads the files of its conversation, and writes a file without a sandbox
- #550 feat: a second web search provider, and search options (language, recency, site, next page)
- #551 feat: small tools: time zone and date arithmetic, edit an image, describe an image by address
- #552 feat: a bot stuck in a loop cannot flood a tool server
- #880 feat: a bot's reply can show validated cards within policy ceilings using DroverHand's own controls, with normalized `https` board links
- #924 feat: card contracts: one CardSpec for every kind of card a bot sends, its limits, its words and its plain-text fallback
- #925 feat: answering a card: the person's message carries an answer part, the server writes its words, a second answer is refused
- #926 feat: cards in the conversation's view models: drawn from stored parts, with every state and its exact words
- #927 feat: the card frame, the choice list, quick replies and the picker in the native client
- #928 feat: the short form a bot sends, drawn in the card frame
- #929 feat: the checklist, the table and the board a bot sends, and a card kind this app does not know
- #930 refactor: approval, takeover, file and delegation cards share the one card frame
- #905 feat: cards a bot can send: choices to pick from and a board of figures (the proposal; built by the issues above)

**Interface specs.** [agent-cards.md](ux/agent-cards.md): build #924, #880 and #925, then #926, #927, #928 and #929, then #544 and #930. The credential, tool server and routine cards (#207, #488, #490, #510, and #158 in milestone 17) are drawn in the same frame.

### 16 Sandbox experience

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/16) · 43 issues

**Goal.** See, watch and take over a sandbox with nothing to set up, work with its files, and give a bot a credential it can use without reading it.

**Issues.**

- #141 feat: a second hosted sandbox provider beside the one in use
- #207 feat: a bot asks for a credential on a card, DroverHand keeps it, and the bot gets only a handle
- #210 feat: taking over a bot's screen stops anything a bot left running in that sandbox
- #393 feat: credential broker, an authenticated egress proxy for sandboxes
- #394 feat: the credential broker swaps placeholders for real values on bound hosts only
- #396 feat: redact sandbox secrets in every encoded and partial form
- #395 feat: start sandboxes with secret placeholders, broker trust, and egress locked to the broker
- #397 feat: manage sandbox secrets in the native client
- #414 feat: browse, download, upload and manage a bot's sandbox files
- #415 feat: recover files from a retiring sandbox
- #416 feat: sandbox files view in the native client
- #503 feat: a bot reads a page in its browser as text and numbered controls, and acts by number
- #502 feat: saved sign-ins a bot can use in its sandbox browser without ever seeing them
- #505 feat: a bot's work folder survives its sandbox being replaced
- #508 feat: a bot that reaches a payment hands the screen to its person, who pays there
- #636 fix: an allowed host the editor accepts can fail at the provider with no reason, and wildcards cannot be saved
- #640 feat: sandbox status says when it pauses, who shares it, its network, and why it stopped or did not start
- #641 chore: sandbox follow-ups: retry-aware status codes, a hosted request limit, binary file writes for bots
- #642 feat: a bot can work in a child bot's sandbox, a screen hold ends after an hour, a removed bot's processes stop
- #650 feat: an interactive terminal in a bot's sandbox: live output, live typing, a shell that keeps its place
- #651 feat: a live view of a sandbox's screen with direct keyboard and pointer input
- #504 feat: each bot gets its own screen in a shared sandbox
- #652 feat: open what a bot is serving in its sandbox, at an address only people of the space can reach
- #653 feat: save a sandbox as a snapshot, restore it, and start a bot's new sandbox from a saved one
- #654 feat: choose a sandbox's size per bot, and a smaller DroverHand-owned desktop image
- #655 feat: measure sandbox use: how long each ran, how large it was, and what that cost per bot and per space
- #657 feat: bots get a working computer on a self-hosted server with no account anywhere: Docker sandboxes that need no setup
- #658 feat: Docker sandboxes reach the internet with no setup, by named hosts or open without private ranges
- #659 feat: bots on Docker sandboxes get a screen with no setup, from the DroverHand-owned desktop image
- #660 feat: another hosted sandbox provider, turned on by pasting one key
- #1253 feat: a secure input card types one secret into a sandbox screen without the bot seeing it
- #1323 fix: preserve live secret submissions during recovery and resume abandoned claims without retyping
- #663 design: a bot's sandbox a person can see, watch and take over with nothing to set up
- #664 feat: see a bot's sandbox state wherever the bot appears, and open it in one press
- #665 feat: the sandbox page says what state the machine is in, why, and the one thing to do next
- #506 feat: a sandbox that is nearly full says so, and offers to clean up
- #666 feat: a real terminal in the native client: live output, stop, and a shell that keeps its place
- #667 feat: a live screen in the native client: watch, take control in one press, type and point directly
- #668 feat: the sandbox page shows when it pauses, what it may reach, who shares it, what it costs and what the bot ran
- #669 feat: a Previews tab that opens what the bot is serving
- #670 feat: give a bot a working sandbox with one action and one Save, and ask before a Save removes its files
- #671 test: native screen checks for the sandbox page, the screen and the terminal
- #885 feat: a bot uses a credential by its handle in a running sandbox, in a command, a file or a browser field, on every sandbox provider

### 17 Crew at work

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/17) · 38 issues

**Goal.** Show routines that say when they fail, keep work items and check-ins, fit approvals to real work, and put the crew and its activity on their own screens.

**Issues.**

- #80 feat: judged rule conditions, decided by a decision model with a confidence threshold (#1018 is the plan; #1025 offers a person's own sentence back as a rule)
- #1024 feat: write a rule as one sentence in the bot editor, confirm what it does, and try it
- #1026 feat: the suggested rule card in the conversation: Yes and No, then one line that says Rule added or Rule not added
- #152 feat: a bot's history shows what changed and who changed it, and an earlier version can be restored
- #153 feat: skills, how-tos a person writes once and gives to any bot
- #158 feat: a bot sets up a routine when asked in conversation, on a card a person approves
- #159 feat: a routine can be started by a call from another system
- #166 feat: a bot offers to save what it just worked out as a skill
- #167 feat: the Crew screen, the bot hierarchy as a live tree
- #168 feat: the Activity screen, every run in the space and everything waiting for you
- #401 feat: Allow all, a time-bound approval of every ask for one bot and person
- #402 feat: API for Allow all and what it approved
- #403 feat: Allow all control, indicator and Ask again in the native client
- #406 feat: work items a bot and a person keep, with bot tools
- #407 feat: API for work in progress, including runs waiting on you
- #408 feat: tabbed work in progress list in the native client
- #409 feat: scheduled check-ins on unfinished work
- #410 feat: set up check-ins and act on them in the native client
- #417 feat: choose which people may see and talk to a bot
- #418 feat: choose which bots a bot hands work to and takes work from
- #419 feat: a Who it works with section in the bot editor
- #441 fix: tool calls approved together can run out of order
- #443 fix: a summary written while a message is edited can describe a version the person left
- #445 fix: steps in a long conversation are slow: every model call re-reads all of it, with one query per tool result
- #446 fix: an approval answered the instant it is asked is refused, and three smaller run engine defects
- #449 fix: a routine fails unseen, piles up prompts behind a stuck run, or is saved with a time that never comes
- #450 fix: routines stop unseen when clocks differ, dodge the shortest interval, and hide from a demoted admin
- #453 fix: summaries are written and paid for where nothing reads them
- #484 feat: Auto approval: a second model lets through what the person asked for and asks about the rest
- #485 feat: an approval does not stop the rest of the work, and one from unattended work expires
- #486 feat: paying and deleting for good always need a person, whatever has been allowed
- #487 feat: a bot cannot send a stored secret out, and asks before sending a card number
- #492 feat: a routine that watches something and only wakes the bot when it changes
- #493 feat: a routine starts from a signed event from a code host or incident tool, set up from a preset
- #962 feat: a daily cap, stop switch, editor permissions, and a delivery log for calls that start routines
- #495 feat: a bot looks over its connected tools while idle, read-only, and suggests work
- #496 feat: a morning brief: one switch, and a bot tells you each morning what needs you (superseded by #1257)
- #1254 epic: bots take initiative with a game plan, planning passes, outreach, and dreaming
- #1255 feat: a private game plan and initiative settings for each person
- #1284 fix: game plan follow-ups for cost, source, bot switch, and scrolling
- #1256 feat: planning passes from a change instead of a timer
- #1257 feat: morning briefs, heads-ups, and ready drafts
- #1258 feat: dreaming with review and undo
- #1259 feat: initiative activity and steering
- #1260 feat: commitments and open loops
- #499 feat: a bot splits a job into short-lived helpers that run at once and report back
- #547 feat: a bot hands off work without waiting, checks on it later, and can stop it
- #577 feat: pick a routine's time and time zone instead of typing them, and see everything scheduled in the space
- #588 feat: move a bot to another place in the crew

### 18 Shared spaces and channels

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/18) · 29 issues

**Goal.** Share conversations and set space limits, with rooms, chat channels, mentions, read state, pins and passkeys, and export and deletion of a person's data.

**Issues.**

- #363 feat: mention bots and people in group conversations, and route replies and reactions by mention
- #364 feat: per-conversation notification controls: all, mentions only, off, snooze
- #366 feat: pins and bookmarks per conversation
- #475 feat: export everything a space or a person has
- #519 feat: an owner or admin sets a space's limits, and the server applies them
- #520 feat: delete an account, and delete a space
- #521 feat: remove a sent file and get its room back
- #522 feat: share a conversation with the space, and make it private again
- #365 feat: typing and working indicators and read state in shared conversations
- #525 feat: sign in with a passkey
- #526 feat: sign in to a model provider with a personal plan instead of a key
- #1096 fix: stop the provider poll when a person cancels model sign-in
- #714 feat: rooms, the lead bot's members as data on the lead, validated
- #715 feat: rooms, the cap on bot turns between two messages of a person
- #716 feat: rooms, member contributions in the lead's conversation, reusing the delegation checks
- #717 feat: rooms, a person may mention any member bot
- #718 feat: rooms in the native client, members speak in turn and the stop is explained
- #719 feat: rooms in the bot editor, a team section and the per-space turn cap
- #722 feat: chat channel, the Domain interface and its conformance suite
- #723 feat: chat channel, records, link codes and the fixed reply to unlinked senders
- #724 feat: chat channel, a linked message lands in the person's main conversation
- #726 feat: chat channel, the deployment policy rule and the hosted preset row
- #725 feat: chat channel, the first adapter by polling with a free bot token
- #727 feat: chat channel, the link flow and its screen in the native client
- #729 feat: draw typed emoji in messages in every target
- #730 feat: reaction picker with free emoji and normalization to meaning keys
- #731 feat: push is held only while the conversation is on a visible screen, on any server
- #732 feat: clients report which conversation is on a visible screen
- #733 feat: pinned messages enter the bot's context as quoted reference data with a size cap
- #1237 feat: @bot and @#conversation from any chat bring a bot or a conversation in as context

### 19 Voice and memory

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/19) · 19 issues

**Goal.** Speak to a bot and hear replies, shorten a conversation to fit the model, cache prompts where a provider offers it, search what a bot remembers, and fall back to another model during a run.

**Issues.**

- #64 Apply a bot's memory settings in the runtime (compaction strategy and thresholds)
- #161 feat: a bot finds what it needs from past conversations and older notes by meaning
- #399 feat: a run moves to the next model when its model is unavailable
- #400 feat: reorder fallback models and see model switches in the native client
- #411 feat: speech interfaces and a compatible-endpoint speech adapter, hosted or self-hosted
- #412 feat: transcribe and read-aloud endpoints with per-person speech model choice
- #413 feat: voice in the composer, read aloud, and Voice settings in the native client
- #154 feat: speak a message to a bot, and have a reply read aloud
- #497 feat: one Files screen for everything your bots have made, with earlier versions kept
- #498 feat: tell your bots about yourself once, bring notes in from elsewhere, and see what each run is given
- #500 feat: call a bot: a live spoken conversation you can interrupt
- #501 feat: a bot calls you when it matters
- #1225 feat: phone calling domain interface (IPhoneCaller), fake caller, and adapter conformance suite
- #1227 feat: Bland phone-calling adapter and space setup with encrypted key storage
- #1228 feat: phone.call with an Ask me first or Call without asking grant, capability-based provider selection, and space-owned call records
- #1229 feat: phone.status and phone.transcript built-in tools and documentation
- #532 feat: a long conversation is shortened to fit the model's context, and a message that cannot fit says so
- #533 feat: prompt caching where a provider offers it, with cached tokens in usage and cost
- #535 feat: a bot can be given a required answer shape and advanced sampling settings
- #536 feat: reasoning a provider requires back is kept across the model calls of a run
- #537 feat: a model connection notices when it stops working, waits when told to, and can cap its calls at once
- #581 feat: a model picker with search, price, context size and what each model can read
- #602 feat: search and export what a bot remembers

### 20 Every device

[Milestone on GitHub](https://github.com/Forrest-Technologies/droverhand/milestone/20) · 26 issues

**Goal.** Keep recent conversations readable offline with a send queue, run once in the desktop tray with more than one window, share into the app and open links in it, translate the interface, and check every platform before release.

**Issues.**

- #275 Run the DroverHand native client in the Uno Studio Android companion
- #358 test: run the shared native screen checks on the browser client
- #375 build: serve a preview over HTTPS so the browser build works from another device
- #478 chore: remove dead settings and unreachable code
- #480 test: run engine, wake-up, redaction, session, usage and preview cases that have no test
- #481 test: client streaming has tests, and every server route has a client method
- #494 feat: teach a bot a task by doing it once on its screen
- #586 feat: see the rules of this server on Status, and change a tool connection's trust and protocol after adding it
- #601 feat: usage shows what the space spent in any period, how close it is to its limit, and saves as a file
- #606 feat: offline, the app says so, keeps recent conversations readable, and sends what you wrote once it is back
- #607 feat: on desktop, DroverHand runs once, stays in the tray, can start at sign-in, and opens more than one window
- #605 feat: links into the app: copy a link to a conversation, open DroverHand links in the installed app
- #608 feat: share into DroverHand from the browser and desktop, and quick actions from the home screen
- #609 feat: the interface can be translated, and dates and numbers follow the device's format
- #610 feat: wide screens show a list beside its detail on Bots, Models and Tools
- #615 build: a Linux download that runs on any distribution, and a published key to check it against
- #616 build: the Android preview states the Android versions it supports, and CI starts it on the oldest one
- #618 test: open the browser client that the Docker image serves in a real browser
- #620 feat: background task failures are logged, and a person can send crash reports to their own server
- #621 test: unit tests for the native client's own logic
- #622 test: desktop notifications and the Android rules for outside input have tests
- #623 test: a test class for each view model that has few or no tests
- #624 test: screen checks open every screen, and cover the wide layout, light theme, a long reply and a dropped stream
- #625 test: every screen the checks open is audited for accessible names, target size and fit at 360 px
- #626 test: the browser client's self-update, two more browser engines, and native checks that gate a release
- #661 feat: a bot works on a person's own computer through a small connector that asks the server for jobs

## Good first issues

For someone new to the code who wants a piece of work with clear edges. Each is marked `good first issue`.

| Issue | Why it is a good start |
| --- | --- |
| #849 A provider registry | The interface and the conformance suite exist. The work is one descriptor, one registration call and one route |
| #851 A provider author's guide and a sample adapter | Reading two adapters and writing down the path is the fastest way to learn the provider boundary |
| #854 A first external agent SDK as an agent runtime | For someone who knows an agent SDK well. It waits for #852 and #853, so read and review those first |
| #856 The first signed and notarized macOS release | The job exists and has never run with real signing material. An Apple developer account is needed, and the owner will arrange it |
| #857 A signed iOS build from a release tag | A contained release job, with a clear proof: a build a tester can install. The same account is needed |

## Not in this plan

- A hosted service run by the project. The deployment policy keeps that possible. Nothing here builds it.
- A public store listing for the mobile apps.
- Loading provider code at run time. #849 records the decision against it.

## Keeping this file true

This file changes when a milestone is added, split or finished. It never holds the status of an issue. When the plan and an issue disagree about scope, the issue wins and this file is fixed.
