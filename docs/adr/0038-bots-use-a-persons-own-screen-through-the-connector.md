# 0038. Bots use a person's own screen through the desktop app's connector

- Status: Proposed; the driver, how the person stops a bot, and app limits are superseded by [0042](0042-the-screen-runs-through-a-pinned-driver.md); "phones never" is superseded for Android by [0044](0044-an-android-companion-offers-the-phones-screen.md)
- Session holder (a root run) superseded by [0046](0046-a-phone-asks-once-before-a-bot-takes-it-over.md): a conversation holds the screen
- Date: 2026-12-08
- Source: design in [22-your-own-computer.md](../architecture/22-your-own-computer.md), building on the connector of issue 661

## Context

A bot can see and drive a screen today only inside a sandbox ([07-sandbox.md](../architecture/07-sandbox.md#computer-use)). People want a bot to work in the apps on their own desktop, from the desktop app they already sign in to. Issue 661 decides how a person's own computer reaches the server (an outbound connector that claims jobs, paired per space, owned by one person) and leaves the screen out of scope. A personal desktop holds the person's sessions, mail and private windows, so the screen needs a boundary the sandbox never needed: the person can always see that a bot is acting, and can always stop it.

## Decision

- The screen is a sixth layer of the connector in issue 661, not a second channel. The same pairing, `ConnectorBearer` credential, job table, lease and `ConnectorBroker` carry screen actions. A screen job is one more `kind`.
- Only the desktop app on Windows, macOS and Linux offers the screen. The command-line connector never does, because nothing on the computer would show that a bot is acting. The phone and browser builds never include screen code, because app store rules limit apps that read the screen or drive input.
- Bots reach it through five tools of their own, `local.screenshot`, `local.click`, `local.type`, `local.key` and `local.scroll`, granted on the Tools tab like any other tool and never granted to new bots. They are risky, a screenshot taints the run, and their arguments and results match the `computer.*` tools, so the existing picture and screen reader paths carry the screenshot. There is no handover tool: the person is at this screen and the bot asks in the conversation.
- The screenshot is never stored. Its bytes go from the connector's result to the waiting call in process.
- The tools are separate from `computer.*` and from `local.run`. A grant for a throwaway sandbox or for commands in a folder never reaches the person's own screen.
- A call runs only when the run acts for the connector's owner (issue 661, step 6), the root run came from the person's own message (never a routine or an initiative), the person approved the screen for this conversation (one prompt, its own sentence, separate from the folder approval), the desktop app is open with "Let bots use this screen" on, and it is not paused. One root run holds the screen at a time.
- The person always wins. For a whole screen session (first screen job to 120 seconds after the last), a native frame around the display shows that a bot is acting. Any key or pointer input from the person during the session, or Pause in the app, stops the bot's current action, pauses the screen, and tells the run in words. Only the person resumes it, from the app.
- The device checks every action before it touches the system: coordinates inside the reported screen, key names from the same fixed list as the sandbox, text within the same limits. The server cannot widen what the device does.
- `AllowLocalScreen`, a deployment policy rule, is the operator's off switch for the five tools.

## Alternatives considered

- Reuse `computer.*` with a target argument. One grant would cover a throwaway sandbox and the person's own machine, which are not the same risk.
- A WebSocket from the app instead of the job channel. Lower latency, but a second transport, credential path and lease model beside issue 661's, for the same computer.
- A separate agent program or system service. It would act with no visible app, and need its own install, signing and updates.
- The server connects to the computer (remote desktop, an opened port). Needs inbound reachability and holds a credential to the person's machine on the server.

## Consequences

Bots can act in the person's real apps. Screenshots of a personal desktop go to the bot's model provider or its screen reader, and redaction cannot reach pixels; the approval card and the app say so. Each desktop system needs its own capture, input and input-watch code by interop, and macOS needs three system permissions and a signed build; Wayland sessions and phones are out until they have one. The screen is only as available as the desktop app is open. A screen action costs one claim round trip, so screen work is slower than in a sandbox; a long-lived socket can replace the claim later without changing the tools.

## Reopen when

Claim latency makes screen work unusable in practice, or a person needs a bot to use their screen from a run another person started.
