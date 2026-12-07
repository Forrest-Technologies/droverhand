# 0030. A working bot shows its work as a trail, a ticker and a live edge, as a person chooses

- Status: Proposed in its pull request
- Date: 2026-11-29
- Source: the owner's ask of 2026-11-28, issue #1147
- Supersedes: [0022](0022-live-line-goes-around-the-frame-in-the-accent.md), and DESIGN.md and 09-design-direction.md where they say a line travels around a working frame

## Context

ADR 0022 sent a line of light around the composer, a running tool's card, the work ledger and a timeline node while
work ran. A line circling a frame has since become a common way for software to say it is busy, so it no longer reads
as DroverHand's own, and it says only that something is happening, not what or how much. The owner asked for a liveness
that is distinct and useful, and for the pieces to be offered as a choice made in one click.

## Decision

The line that travels around frames is removed. What a working bot is doing is shown at the live edge of the
conversation, at its foot just above the composer, by up to three pieces. The strip floats over the foot of the
list rather than being part of what scrolls, so its coming and going never moves what a person is reading:

- **The trail**: one tick for each real step of the turn the run writes (reasoning, a tool call, words written), oldest
  first. A bot's own step is `ion` while it is on it, a tool `ember` while it runs and then green or red by how it
  ended, and a past step the quiet text color. The newest live tick carries the bloom. A new tick is laid once over
  220 ms; nothing loops. The trail draws at most 24 ticks and counts the earlier ones (`+7`).
- **The ticker**: the state in words (thinking, the tool that runs, writing, waiting for you), typed out once over
  420 ms each time the state changes.
- **The live edge**: a mark where the answer grows. It breathes like the visor while the bot thinks, is a chip naming
  the tool while one runs, and stands lit and still while the bot writes.

A person chooses one of six styles in Appearance, kept with their account like the theme, mode and accent: Trail and
ticker (the default), Ticker, Live edge and ticker, Trail, Live edge, All three. The trail and the live edge together
without the ticker are not offered: two marks with no words.

A running tool's card, disclosure, ledger and timeline node take a still `ember` edge while it runs. When a person
watches a tool card's tool succeed, its edge turns green, holds for half a breath and eases back to rest over the other
half, once; a failure stays red. The bar that used to lie across the top of an ended card is gone: it ignored the
frame's corners. The composer shows only Stop in place of Send.

With reduced motion each piece is still: ticks are simply there, the ticker's words appear whole, and the live edge is
lit without breathing. A theme that fades its live states fades the ticker's words in once.

## Alternatives considered

- Keep the traveling line and recolor it again. It is the common effect the owner wants to leave.
- One fixed style for everyone. Each piece serves a different reader: the trail shows how much work was done, the
  ticker says what is happening, the live edge marks where the answer will appear.
- Every combination of the three. Seven rows read as a wall of settings, and trail with live edge says no words.

## Consequences

DESIGN.md says each live state is also said in words. With Trail or Live edge alone the words are not drawn; the
strip still names the state and the number of steps to assistive technology, and the status line under the composer
still says the state when it is shown. That exception is the person's own choice and is recorded here.

The theme file keeps `motion.travel` and `motion.travelLine` so existing theme files still read: the first times the
visor's sweep while a tool runs, the second is now the weight of a trail tick.

## Reopen when

People cannot tell what a bot is doing from the style they chose, or the default reads as common again.
