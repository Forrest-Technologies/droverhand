# 0061. Front Office opens on conversations

- Proposed for review on 2026-12-22 following the owner's workspace design review.
- Supersedes the initial mode, conversation presentation and reply action placement in [0021](0021-front-office-black-and-accents.md) and the Front Office surface values in [0036](0036-surfaces-by-fill-and-a-derived-control-edge.md). Refines the placement of live activity in [0030](0030-liveness-is-a-trail-a-ticker-and-a-live-edge.md). The neutral focus and running frames of [0041](0041-focus-and-running-frames-take-no-accent.md) still apply.

## Context

People switch between reading, directing a bot and checking its work. Repeating the same portrait, controls and frames on every reply obscures the conversation. A long form stretched across the same window wastes the space a list of choices could use. The shared client needs to adapt to the available pane, including when the sidebar or device text size changes.

## Decision

Use Front Office in system mode for a new selection. Preserve the account preference, device override, space theme validation, black mode and allowed accents. Keep Daybreak available, including its existing fallback for an unrecognized account choice. Never write a preference during startup.

Give Chats the first position in the rail. Keep Projects, Crew, Connections, Computers and Settings reachable in both the rail and phone dock. A preview may use the current conversation's already loaded, visible text. Other rows use the metadata and attention state the inbox has. Opening the rail must never fetch other histories.

Put bot identity in the header. In the theme layout, read direct replies on the page and use a neutral fill for a person's own message. Keep author labels in shared chats. Put the chosen model and monochrome Send inside the composer. Keep a settings button when the model label is unavailable. Keep time and actions available by touch, keyboard and pointer. Collapse only adjacent tool history that can be reopened without losing order, actions or day boundaries.

Use a single moving indicator for work in the conversation. Keep a static status when motion is reduced. Keep all stored looks, pictures and sprite sheets. Small automatic portraits draw from the same character families as the editor.

Use the available width for lists, forms and inspectors. A change in width must preserve draft contents, active decisions, focus paths and where the person was reading. Back and Escape still consult the current view's busy and discard guards.

## Consequences

This is a shared React and React Native presentation change. No server contract, permission, background request or persistence migration is needed. The approved sample is a visual reference only. The production screen can show different actions and metadata depending on capabilities, role and available data.

The offline reading and navigation checks exercise the new default and the saved theme separately. The client test suite checks contrast, large text, reduced motion, excerpt boundaries and grouping across midnight.
