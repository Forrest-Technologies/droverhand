# 0046. A phone asks once per conversation before a bot takes it over, and a screen is held by a conversation

- Status: Accepted
- Date: 2026-12-11
- Source: [24-android-companion.md](../architecture/24-android-companion.md), [22-your-own-computer.md](../architecture/22-your-own-computer.md); supersedes the per-app question on a phone in [0044](0044-an-android-companion-offers-the-phones-screen.md) and the root-run holder of [0038](0038-bots-use-a-persons-own-screen-through-the-connector.md)

## Context

On a phone the first real test failed three ways. The screen was held by the root run of the person's first message, so each next message, a new root run in the same conversation, was told the screen was "in use by another conversation" for two minutes. The person chats in DroverHand, so DroverHand is in front, and a bot is never let into it, Home included, so it could not leave. And the first action in each app was refused while its question was open, so the person had to answer and then tell the bot to try again, app by app.

## Decision

- A screen session is held by a conversation (and the connector that claimed it), not a root run. Every run of that conversation is let in. Pause and then Resume frees the screen at once. The in-use sentence names the bot that holds it, when it frees itself, and how the person frees it.
- On a phone, Home presses from any listed window, an app no bot is let into included: it leaves the app and does nothing in it. Every other action there stays refused.
- An action that opens the person's question waits up to 60 seconds for the answer, and goes on at a yes.
- A phone asks once per conversation for the whole phone ("Atlas needs your yes to use CPH2749.", Allow or Don't allow), not once per app. Its first switch is "Full auto": on, no question. Password and money apps keep their own switch, and what no switch lifts is unchanged. A desktop still asks per app.
- On a phone, a touch inside an app no bot is let into (DroverHand, the system's interface) does not pause the bot.

## Alternatives considered

- Keep the run as holder and release it when the run ends: the device cannot see a run end, and a person's next message is the same work.
- Keep the per-app question on a phone: a phone shows one app at a time and the person is holding it, so one question per conversation is the takeover they decide on; app by app it was a chore that blocked the bot.
- A Home tool on the server: the device must still let it out of a refused app, so the rule belongs on the device.

## Consequences

Two runs of one conversation could act at once; the one pointer is still taken one job at a time. A yes for the whole phone covers every app the person has not refused for the conversation, so "Full auto" off no longer means each app is asked about.

## Reopen when

People want to approve single apps on a phone again, or a conversation's runs need to be kept apart on the screen.
