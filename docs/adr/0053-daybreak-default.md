# 0053. Daybreak is the default theme

- Status: Proposed in its pull request
- Date: 2026-12-17
- Supersedes [0021](0021-front-office-black-and-accents.md) only in the choice of default.
- Source: [Conversation and composer redesign](https://github.com/Forrest-Technologies/droverhand/issues/1827)

## Context

The conversation needs a clear distinction between the person's action, the bot's activity and work handed to another bot. The new identity uses blue, cyan and violet. Recoloring Front Office would change a look people have already chosen.

## Decision

Ship [Daybreak](../architecture/09-design-direction.md#daybreak-the-default) as a separate built-in theme. Use it in dark mode on a new device. Older mode-only settings retain their mode. A saved theme keeps its id, accent, mode and activity style.

The brand colors supply the starting palette. Adjust the shades for contrast and separation in each mode. Use the bundled Inter face. Keep bot identity independent of the theme and keep the existing choice between bubbles and document replies.

## Consequences

Every shared screen receives the same tokens. The startup surface follows the default palette until the app loads a saved choice. Revisit the default if usability checks show the three roles are hard to distinguish.
