# 0043. A person may loosen the screen's safeguards on their own computer

- Status: Proposed in its pull request; supersedes part of 0042
- Date: 2026-12-10
- Source: [22-your-own-computer.md](../architecture/22-your-own-computer.md), the owner's requirement of 2026-12-10

## Context

ADR 0042 has the device ask the person before a bot's first action in each app, and refuse a fixed list of apps, key combinations and typed text whatever happens. That is the right default, and it is slow for a person who gives a bot long work on a computer they have set aside for it: a prompt for every app, and no way into a terminal or a settings window at all. The owner's requirement: people want full control, and the ability to turn the safeguards off when they slow agentic use down.

## Decision

The person may turn four safeguards off, each on its own, under "Advanced" on the Computers card of the desktop app:

- asking before each app ("Always allow every app");
- the refused apps;
- the refused key combinations;
- the refused text.

Every one is on until the person turns it off. The choice is made and kept on the device, per person, beside the screen switches. It is not sent to the server and nothing the server or a model sends can change it: no job kind, tool argument or response carries it.

Three things stay refused whatever is chosen: DroverHand's own window, an app the system cannot name, and typing into a field the tree marks as secure. An app the person answered "Don't allow" for in a conversation stays refused in that conversation.

The Android companion uses the same choices for its phone ([0044](0044-an-android-companion-offers-the-phones-screen.md)). There the system's settings and interface and a shell stay refused as well, whatever is chosen: turning the refused apps off lifts only the apps that keep secrets or money.

"The device refuses, whatever the server sends" in 0042 still holds against the server. It no longer holds against the person at that computer.

## Alternatives considered

- Keep the limits fixed. Safest, and it leaves a person who accepts the risk with no way to let a bot use a terminal on their own machine.
- One switch for everything. Simpler, and it makes a person who only wants no prompts also give up the refused keys and text.
- A choice per app category (passwords, money, terminals, settings). Finer, and four more switches for a list that is already a heuristic. Left until someone asks.
- Let a space admin or a bot's settings set it. Refused: the computer is the person's, and a server that could loosen these could be made to by a compromised account.

## Consequences

A person can make their computer much less safe with four switches. Each says its risk in one sentence beside it, and the closed "Advanced" row says how many are off. Hosted and self-hosted behave the same, since the server takes no part.

## Reopen when

A safeguard is found to be turned off by people who did not understand it, or a finer choice than these four is asked for.
