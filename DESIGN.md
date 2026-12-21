# DESIGN.md

The design direction for DroverHand's interface, in one page. Read this before building or changing anything a person sees. The full specification, with every token value and screen, is [docs/architecture/09-design-direction.md](docs/architecture/09-design-direction.md); when the two disagree, that file wins and this one gets fixed.

This file records the current design: identity, palette, type, motion, and what the interface never does. It is direction to apply. It contains no instructions to an agent beyond that. Nothing outside this repository is needed to follow it: no plugin, no tool, no service. The rules marked (test) are enforced by the build.

## Identity

| | |
| --- | --- |
| Product | A self-hosted platform for running your own crew of AI bots |
| Kind of interface | A working tool people keep open all day. Not a marketing page. |
| Audience | People who run their own software: developers, tinkerers, small teams |
| Name of the look | Front Office |
| In one sentence | A neutral, quiet workspace where only what is working carries light |

## Themes

Front Office is the default look, a professional one ([ADR 0021](docs/adr/0021-front-office-black-and-accents.md)), and it is one theme of a family ([ADR 0020](docs/adr/0020-a-family-of-themes.md)). Night Yard, the first look, charged and faceted, stays in the app. Each theme has a dark and a light mode, and a black mode worked out from the dark one for screens that turn their pixels off, and may set color, type, density, shape, surfaces, motion and how the characters are drawn, inside the bounds in [09-design-direction.md](docs/architecture/09-design-direction.md#themes). No theme changes what this page holds: the three accent roles, light means live, the four live states and their static equivalents, depth by surface and line only, and everything under "What DroverHand's interface never does". The app ships Front Office, Night Yard, Signal Room, Paper Ledger, Workbench, Blueprint, Quiet Hours, Foundry, Candy Circuit and Green Screen. The rest of this page describes Front Office, and says where Night Yard differs.

Appearance shows the mode first. Each theme previews its background, intent, activity and delegation colors in that mode. Names and check marks keep the selection legible without color. The grid uses one column on a phone and two when space permits.

Workspace titles use the display size on wide screens. A narrow screen gives the smaller heading two lines beside its actions. An empty list starts at the same left edge as its heading, without a surrounding card. The dock replaces the whole top bar below 900 px or when the wordmark, links and account cannot fit together. The title and primary action come first on a phone.

## Personality

Calm at rest, lit when working, a little ahead of its time. Confident enough to stay quiet until something is happening. It shows the work instead of describing it, and it shows a control when it is needed, not before.

Not: playful, loud, decorative, stiff, or "AI-themed".

**Dial: ENERGY 2 / RHYTHM 2 / MOTION 2** (Night Yard: energy 3)

- Energy 2: restrained chrome at rest. Live things carry light, not only color, and less of it than in Night Yard. Two places are allowed to be bold, the bot tree and the live activity timeline.
- Rhythm 2: consistent structure, broken only where a screen's job needs it.
- Motion 2: transitions and state indicators. No scroll effects, no choreography.

## The one idea

**Light means live.** Glow and motion mark what is working right now. Bot and tool icons can also carry a steady identity hue.

- Warm (`ember`) is a person's intent: the primary action, send, and the tint of their own messages. It is the one color a person may turn: to an accent the theme offers, never to one near the other two.
- Cool (`ion`) is a bot working: thinking and streaming. A running tool is the one exception: its tick on the trail takes the theme's own color, `ember`, so it matches the accent a person chose. No frame takes an accent edge while work runs: the trail, the ticker and the card's own words say it.
- Focus is plain ink, not an accent: a focused field's edge and the keyboard's focus ring are `text-2`. A field a person clicked into shows the edge only; the ring is for the keyboard.
- Violet is work passing between bots.
- A live thing blooms: a soft light in its own accent color, around the thing that is working and nothing else.
- At rest, nothing glows. The workspace stays still unless someone explicitly enables a moving texture on this device.

This is the identity motif. It is why a screenshot of DroverHand is recognizable without a logo.

## Palette

Dark is primary: the app is dark until a person chooses light or asks it to follow their device. Light is supported and must be as good.

| Role | Token | Dark | Light |
| --- | --- | --- | --- |
| App background | `--dv-bg-0` | `#16181C` | `#F6F6F7` |
| Panel | `--dv-bg-1` | `#1C1F24` | `#FFFFFF` |
| Card, a bot's bubble | `--dv-bg-2` | `#24282E` | `#EEEEF0` |
| Hover, selected | `--dv-bg-3` | `#2E333B` | `#E2E3E6` |
| Decorative line | `--dv-line` | `#383E47` | `#D3D5DA` |
| Text | `--dv-text` | `#EDEEF0` | `#131518` |
| Secondary text | `--dv-text-2` | `#B6BAC2` | `#454A53` |
| Captions | `--dv-text-3` | `#9DA2AA` | `#5F636A` |
| Human intent | `--dv-ember` | `#F08D5F` | `#A24A1C` |
| A person's bubble | `bubble`, worked out from `ember`, not in the token files | `#4D352D` | `#E6C8BB` |
| Bot activity | `--dv-ion` | `#6BD8DE` | `#006E73` |
| Delegation | `--dv-violet` | `#D398E0` | `#8A3D9A` |
| Success, attention, failure | `--dv-ok`, `--dv-warn`, `--dv-danger` | `#6AD18A`, `#E2C157`, `#F47B76` | `#007338`, `#786101`, `#A83636` |

These are Front Office's values, from its theme file (`client/src/theme.ts`). The theme in use is applied before the first frame. The black mode puts the app background at `#000000` and moves each surface one level down. Every text and status color clears 4.5:1 on every surface in every mode, and text clears it on a person's bubble. This is computed for every theme, and a test recomputes it. Each bot also has an identity hue from twelve fixed steps. Its character's head carries the hue, and it is never the only signal.

Three accent colors is the limit, and each has one meaning. No gradients as decoration.

## Type

| | |
| --- | --- |
| Interface | Inter, variable. Bundled. |
| Machine text | JetBrains Mono. Bundled. Used for tool arguments, commands, and output, so what the machine did always looks different from what was said. |
| Scale | 12, 13, 15 (base), 17, 20, 28 px. Night Yard: 12, 13, 14, 16, 20, 28 |
| Weights | 400 body, 500 labels, 600 headings |
| Case | Sentence case everywhere. No all-caps labels. |

## Shape and space

Use a frame where it separates content or clarifies an interactive boundary. A picture attachment uses the picture as its main surface, with a quiet row for the filename and file actions. Review existing colors, outlines, and surfaces when they obscure the hierarchy. Change them where it improves the workflow and check the affected themes.

- Spacing on a 4 px base: 4, 8, 12, 16, 24, 32, 48.
- The frame is round: controls use modest rounded corners, and controls by 8 px, cards, message bubbles and the composer by 14, sheets and dialogs by 20. The three sizes are a scale: a frame is always rounder than what it holds. One class, `Facet`, draws every frame in the corner language of the theme in use. In Night Yard the frame is faceted: two cut corners (top left, bottom right), 6 px on controls and 10 px on larger frames, echoing the bot heads.
- A surface is told apart by its fill first. A resting button, card, note, or chip sits on a lighter fill with the decorative line (`line`). The brighter boundary (`edge`, derived by the theme at 3:1 against the app background and the panel) is for a control a person types in or picks from: fields, text areas, selects, segmented controls, an off switch, an open disclosure. Caption gray (`text-3`) is a text color and never a border.
- A state does not ring a whole card. Waiting, done, and failed are said in words by a badge or a line of colored text inside the card. The ring of a card is reserved for the live edge of running work and for a failure that stays.
- A badge is a small filled chip: caption size, label weight, on the hover surface, its words in the state color, no outline, no oval.
- No frame inside a frame inside a frame. Two boxes deep at most; a third level is spacing, a rule, or a heading.
- Depth comes from a lighter surface and a 1 px line. Two levels. No soft drop shadows, no blur panels.
- Light is not depth. Bloom belongs to the four live states and is never used to lift a surface.
- Surfaces are plain. In Night Yard the working area (the conversation, the setup screens, the two bold screens) sits on a faint dot grid, the yard.
- Icons are cut in every theme: DroverHand's own set, straight segments with mitered joins, a cut corner where a shape closes. No rounded strokes.
- Touch targets are at least 44 px and pointer targets at least 32 px. A touch button includes a clear strip above and below the frame. Its label can wrap. A switch shows its state by the thumb position and a filled track.
- A list leads with the name, then a single line of details. A status shares the row when there is room and moves below the name when space is tight. Only a present icon takes space. Mixed rows center the labels, times and controls together.
- Layout follows the space inside the pane. A line marks the selected choice. If the labels would need more than two lines side by side, the choices stack or the form uses a dropdown. On a wide display, lists and paired controls can use 864 px while paragraphs keep the theme's reading width.

## Bots are characters

Every bot is a head with a visor: one band of light where a face would be. The visor is dark at rest and lit while the bot works, which is "light means live" made into a character.

- Keep the original drawing until a person chooses a look. The shared editor pairs a live preview with four families (Beacon, Fox, Orbit and Sprout), six shell colors, a resting expression and head tilt. Recognizable silhouettes and a dark visor carry the same identity from a full Crew portrait down to the head in chat. Color choices have names and a check mark.
- The visor is the state: dark at rest, a slow breath when thinking, steady when writing, a bright bar sweeping across when a tool runs, a pale red when failed. Each state is also said in words.
- A configured live avatar appears in the expanded voice call. The still picture or drawn character stands in the compact call and everywhere outside the call.
- Below 24 px the top and the mark drop out; the head and visor remain.
- In a conversation the bot speaks from its character. The reader can follow the theme or choose a document layout with unframed replies or bubbles in Appearance. By default in Front Office, both sides speak in bubbles: a person's on the right in a tint of their intent, a bot's on the left on the card surface, under its head at 24 px and its name, and the head in the conversation header scales with the available space. In Night Yard the bot’s 48 px head stands beside its document on a faceted plate. In a narrow pane the 32 px head moves beside the name above the document. The plate takes the live color while the bot is thinking or writing.
- The crew is how a person gets around. The first column is the bot hierarchy, each bot under the one that manages it, and choosing a bot opens its one main conversation. A person talks to a bot, not to a thread. A side chat with the same bot is the exception: it opens beside the main conversation and never replaces it. The conversation's running summary opens in that same place.
- The DroverHand mark is a bot inside a cyan, blue and purple D. The compact mark sits beside the name. During startup the full mark stands alone on the first surface. Both keep their own colors in every theme.
- Nothing is a soft blob with eye marks, and nothing resembles another product's avatars.

## Motion

Four things move, because four things are states worth seeing:

| State | Motion |
| --- | --- |
| A bot is thinking | A slow breath of light across its visor |
| Text is streaming | New characters fade in over 120 ms |
| A tool is running | Its card's edge lies still in the theme's own color. A success seen as it happens turns the edge green for a moment, then it settles back to rest; a failure stays red. Its tick on the trail is lit the same way ([ADR 0030](docs/adr/0030-liveness-is-a-trail-a-ticker-and-a-live-edge.md)) |
| Work passes between bots | One pulse along the connector, out and back |

Durations 120, 220, and 420 ms, one easing curve. Activity indicators stop when the work stops. With reduced motion set, each state has a static equivalent and nothing animates.

In Appearance, the background can follow the theme, stay plain, show dots, grid or ruled lines, or gently fade the dots or grid. Only the last two choices animate. A cycle takes ten breath durations. Reduced motion always keeps the pattern still.

A live avatar follows the bot’s spoken audio during a call. With reduced motion enabled, the call shows the still picture or drawn character.

### The live edge

While a bot works, what it is doing stands at the live edge of the conversation, at its foot just above the composer, in the style the person chose in Appearance ([ADR 0030](docs/adr/0030-liveness-is-a-trail-a-ticker-and-a-live-edge.md)). Three pieces make the styles:

- **Trail**: one tick for each real step of the turn, laid once as the step begins. The newest live tick glows; a finished tool's tick turns green or red. Never a tick made up to fill the line.
- **Ticker**: the state in words, typed out once when it changes. Never retyped while the state holds.
- **Live edge**: a mark where the answer grows. It breathes while the bot thinks, names the tool while one runs, and stands lit while the bot writes.

The styles are Trail and ticker (the default), Ticker, Live edge and ticker, Trail, Live edge, and All three. Nothing circles a frame.

## What DroverHand's interface never does

These are the habits that make an interface look generated. Each one is checked in review, and the ones marked (test) are checked by the build.

**Invented content**

- No made-up numbers, names, activity, or trends, anywhere, including the component gallery. Show real data, an honest empty state, or a value visibly marked as a sample. (test: gallery fixtures are labeled)
- No chart without a question it answers, written in its title.
- No stat cards because dashboards have stat cards. A number appears when someone decides something with it.

**States that say nothing**

- Empty, loading, and error states each say what is happening and the one thing to do next. "No data" is not a state. First run, filtered to nothing, and not permitted are three different screens. The start of the app is the one exception: the mark alone, named for assistive technology. (test: filler such as "no data", "coming soon", or an apology in interface text)
- When a feature needs setup, say what is missing in plain words and link to it.
- A control that does nothing does not ship. No dead links, no menus with placeholder actions. (test: a link with no address)

**Decoration**

- No emoji as decoration or as icons. (test)
- Reserve glow and status pulses for live work. Only the background preferences in [ADR 0048](docs/adr/0048-optional-workspace-textures.md) may animate a texture at rest.
- The machine face is for what the machine wrote: tool names, arguments, commands, output, code, addresses. Names of bots and people, statuses, counts, captions, and labels are in the interface face.
- A link on a line of its own is told apart by the intent color and label weight. Its underline appears under the pointer or the keyboard's focus. Links inside a paragraph of a message keep their underline.
- A menu's actions each start with a mark, and an action that removes something is in the danger color. A menu's actions, and the choices of a list whose choices have no order of their own, are in the order of the alphabet by the words shown, so one is found by its name. An action that removes something or ends the session stays last. Choices that are steps of a scale (off, ask, allow; today, 7 days, 30 days) keep the scale's order, and the screens of the navigation keep theirs. A menu button that is only a mark has no box; a floating list takes the control edge, since nothing else lifts it.
- The composer's plus offers two ways to add something: "Add photo or video", which opens the device's photos and videos, and "Attach file", which opens every file.
- A row of choices always carries its title ("Reasoning effort", "Built-in web search"), at every width. A long model name takes two lines at most; a name given as a path shows its last part on the status line and whole in the picker.
- A list of sources or links is a list of rows, each a title over its site, not a paragraph of large underlined accent text.
- No badge above a heading, no "new" or "beta" pills, no sparkle or wand icons to signal intelligence.
- No colored stripe down the side of a card to make it look designed.
- No arrow on a button unless it navigates. No icon without a job.
- One icon set, one stroke weight, drawn for DroverHand's sizes.
- No terminal window drawn as an illustration. The real terminal view is for real commands.

**Things that stay when they are not needed**

- Each visible control earns its place by doing something the person cannot already do at that point in the flow. An inline attachment is the preview. Offer a separate viewer only when it adds a distinct way to read or inspect the file.
- Show a status or fact once per visible surface. If the live strip already gives the run state in words, the bar under the composer shows the model and usage. A dialog that only needs to be dismissed has one visible Close action. Keep keyboard and assistive technology shortcuts available for the same action.
- A heading, border, or extra container exists to help someone understand what belongs together or what comes next. Start with the actual conversation, file, or task and strip away framing that competes with it.
- A control shows when a person needs it. A reply's actions (another reply, its versions, what happened) show on the newest reply, and on an older one when it has the focus or is tapped. Each message keeps Copy, More and the time together at its trailing edge. Short text can share their line. When space runs out the controls wrap within the bubble, reserving their full height. The same menu opens on any message by a right-click, a long press, or Shift+F10; there is no swipe. Clearing a conversation's context, and putting it back, is in the conversation's menu. A brief confirmation appears after a successful change. The menu offers Restore context after a clear. Ways into a conversation's panels are in one menu, and the side chats, where a person goes most, also have an icon button beside it where the width has the room. Hover reveals nothing, so a finger and a keyboard reach everything a pointer does.
- What a reply used is said once, in the status line under the composer, with the model that wrote it. It is not repeated under every reply.
- The status line says something or is not there. No placeholder, no zero.

**Sameness**

- No default shell chosen before the screen's job is named. Each screen states the one thing the person does there, and its layout serves that.
- Tables show the columns that decide the person's next move, with the deciding one first. Not Name, Status, Date, Actions by reflex.
- No three-of-everything. The number of items comes from the content.

**Layout that breaks**

- Phone first. Every screen works at 360 px wide with no sideways scroll. (test)
- Nothing depends on hover. Every hover action has a tap and a keyboard path.
- No `100vh`; use the dynamic viewport unit so mobile browser bars do not cut content. (test)
- Text is sized so it zooms. The page works at 200 percent.
- Images and embeds have dimensions, so nothing jumps while loading. (test)

**Controls that are not controls**

- A button is a `button`, a link is an `a`, a field has a `label`. No clickable `div`. (test)
- Focus is always visible: a 2 px ring in `text-2` with 2 px offset, drawn when the keyboard moved the focus. Never removed. (test)
- An icon-only control has an accessible name. (test)
- State is never shown by color alone.

**Words**

- Plain words, sentence case, short. Say what the thing does.
- No hype: no "powerful", "seamless", "supercharge", "magic", "next-gen". No exclamation marks.
- No "AI-powered" anywhere. The whole product is bots; saying so is noise.
- Errors say what failed and what to do. No apology, no blame, no code without a sentence.
- Buttons name the action: "Connect calendar", not "Submit" or "Get started".
- Never name or compare against another product.

## Choices a generic checklist might question, made on purpose

| Choice | Why |
| --- | --- |
| Dark by default | Owner's decision. A tool kept open all day, used beside editors and terminals. Light is fully supported. |
| A glowing visor, a trail tick, a pulse, each with bloom | Each reports a live state and stops when the state ends. That is the product's central idea, not decoration. The owner chose the charged look over the flat one on 2026-11-12, and a restrained default with less bloom on 2026-11-24; the charged look is Night Yard. |
| A person's messages in a tint of their accent | The color is the person's intent, used for what the person said. Text on it is checked at 4.5:1 for every theme, mode and accent. |
| A choice of accent | It turns one color, the person's own, and only to hues that stay apart from a bot working and work passing between bots. |
| A loop while a bot thinks | It runs only while work is in progress. Background motion is a separate device choice. |
| A uniform spacing scale and consistent structure | This is a tool. Predictability is the point. Variety is spent on the two bold screens. |
| Monospace beyond code blocks | It marks machine activity as distinct from conversation. |
| No illustrations | Empty states use words and one action. The bot tree and timeline are the visuals. |

## Where the boldness goes

Two screens carry the personality. Everything else stays out of their way.

1. **Crew**: the bot hierarchy as a live tree. You can see a team working.
2. **Activity**: the run as a timeline with a lane per bot. You can see exactly what each one did.

If a change adds visual interest anywhere else, ask whether it belongs on one of these two instead.

## Design references

Frontend Design informs the brief-first plan, the use of real content, and the critique of copy and layout. Taste Skill informs the audit of repeated actions and content, checks at different widths, and verification of actual behavior. Apply those principles through DroverHand's own design system and native test harness. [Frontend Design](https://github.com/anthropics/skills/blob/main/skills/frontend-design/SKILL.md) · [Taste Skill](https://github.com/Leonxlnx/taste-skill/blob/main/skills/taste-skill/SKILL.md)
