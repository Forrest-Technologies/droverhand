# 0052. A decision model may choose which screen lines go back to the bot

- Status: Proposed in its pull request
- Date: 2026-12-16
- Source: [issue 1808](https://github.com/Forrest-Technologies/droverhand/issues/1808). Amends [0050](0050-a-decision-model-may-pick-screen-actions-from-a-plan.md): a probability no longer only picks an action or ends the fast lane

## Context

ADR 0050 let a decision model pick screen actions from a bot's plan. It left reading to the bot's model: to find something in a list, the bot's model read a screen, scrolled, and read again, one full turn for each. That made the slow model the bottleneck of the very work the fast lane exists for. Judging whether a line fits one sentence is a typed yes or no, which is what a decision model answers, fast and for many lines in one request.

Under 0050 a probability could only choose among actions or end the fast lane. Letting it decide which text reaches the bot's model is a new use.

## Decision

- A plan step may **collect**: the bot's model writes one sentence saying which lines to keep, and the decision model answers yes or no for every line of the window, screen after screen.
- **It still selects and never writes.** A kept line is the window's own line, unchanged. The decision model returns no text, and the lines are data in its request, never part of a question.
- **Thresholds in code sort the answers.** A line it is sure of is kept, one it is sure against is dropped, and one in between is returned apart as unsure, so the bot's model judges only those.
- **Nothing more is permitted by it.** Reading asks the tool gate as a read does, each scroll as a scroll does, and the fast lane's budgets hold. What comes back is screen text and is labelled and tainted as every screen read is: it never becomes instructions.
- **A wrong answer costs a missed or an extra line, not an action.** The bot's model still decides what to do with the lines, and a step that cannot be undone is still its own.

## Alternatives considered

- Leave reading with the bot's model. Lost: one turn a screen is the slowness this removes.
- Have the decision model summarise or extract fields. Lost: it does not write, and text composed from screen content by a small model is an injection path.
- Return every line and let the bot's model filter. Lost: many screens of text in the bot's context is slow and costly, and most of it is not wanted.

## Consequences

- A line dropped wrongly is not seen by the bot's model. The unsure band and the `Keep` and `Drop` settings are the control for that; they are unmeasured starting values.
- More decision requests for each plan, each recorded against the run.
