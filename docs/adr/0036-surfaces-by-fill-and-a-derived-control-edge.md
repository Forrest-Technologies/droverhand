# 0036. Surfaces are told apart by fill, and controls get a derived edge

- Status: Proposed
- Date: 2026-12-05
- Supersedes the 10 px control radius of [ADR 0034](0034-front-office-control-corners.md). Amends the surface values of [ADR 0021](0021-front-office-black-and-accents.md).

Every button, field, card, and pill drew a 1 px border in caption gray (`text-3`), and cards took a colored ring for each state. On a phone the screen read as outlines inside outlines, with the bot's name, statuses, and counts in the machine face. Nothing stood out because everything was framed.

## Decision

- A resting surface is told apart by its fill and the decorative line. Buttons, cards, notes, and chips no longer use `text-3` as a border.
- Each theme derives one more color, `edge` (`DvEdge`): `text-3` mixed toward `bg-1` in steps of 5 percent, the quietest mix that holds 3:1 against `bg-0` and `bg-1`. It is the boundary of a control a person types in or picks from, so those keep the 3:1 a control boundary needs. It is not stored in theme files.
- A badge is a filled chip with its words in the state color. The outlined oval is gone.
- A waiting or finished state is said in words inside the card. The card's ring stays for the live edge of running work (ADR 0030) and for a failure.
- The machine face is for what the machine wrote. Names, statuses, counts, and captions use the interface face. The live strip is one line: trail, words in sentence case, tool name, elapsed time.
- Front Office dark moves from tinted near-black to graphite (`bg-0` `#16181C` through `bg-3` `#2E333B`, `line` `#383E47`, `text-3` `#9DA2AA`), and its radii become 8, 14, and 20 px for controls, cards, and sheets. Touch targets stay at 44 px.
- Reply sources are rows, a title over its site, each a full-width target.
- A standalone link is underlined only under the pointer or the keyboard. Menu actions carry a mark, a removal is in the danger color, an icon-only menu button has no box, and a floating list takes `edge` as its line.
- The model sheet titles its choice rows at every width and holds a model name to two lines.
- A side chat's menu offers the bot's screen under the same condition as the main conversation's header.

## Consequences

Every theme changes, because the shared controls changed; each still passes the contrast gates. The warn ring on a takeover card and the live and failed rings on a tool card remain as documented. The boot color, the web manifest, and the splash color restate the new first surface.
