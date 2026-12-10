# 0041. Focus and running frames take no accent color

- Status: Proposed in its pull request
- Date: 2026-12-10
- Source: the owner's ask of 2026-12-09
- Supersedes: [0030](0030-liveness-is-a-trail-a-ticker-and-a-live-edge.md) where it gives a running tool's card, disclosure, ledger and timeline node a still `ember` edge, and DESIGN.md where it makes the focus ring `ember`

## Context

ADR 0030 kept one accent outline after the travelling line went: a still `ember` edge on every frame whose tool was
running. Fields did the same on focus, with the edge and a ring both in `ember`, on a click as well as on the keyboard.
In a conversation at work this put an orange outline on the composer, on the work list and on each running card at
once. The owner found it gimmicky and asked for it to go everywhere.

The outline also said nothing new. A running tool is already told by the trail, the ticker, and the card's own status
words. A field a person clicked into already has a caret.

## Decision

- No frame changes its edge because work is running. The trail's tick for a running tool stays `ember`.
- A focused field's edge is plain ink (`text-2`, `Tokens.Focus` in the native client). The composer's frame steps
  from `line` to `edge` while the focus is inside it, and takes the focus ink while a file is held over it.
- The keyboard's focus ring stays, two wide with a gap of two, in the same plain ink. A field shows the ring only when
  the keyboard moved the focus there.
- `ember` keeps its other jobs: the primary action, send, links, a chosen reaction, a switch that is on, and the tint
  of a person's own messages.

## Consequences

- Focus is still always visible, and `text-2` keeps 4.5:1 against every surface in every theme, so the ring passes
  wherever text does.
- The accent a person chooses no longer recolors focus. It still recolors what they act with.
- `Disclosure.Running` is removed: nothing reads it.
