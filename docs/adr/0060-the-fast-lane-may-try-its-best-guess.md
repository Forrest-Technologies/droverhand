# 0060. The fast lane may try its best guess before it goes back to the bot

- Status: Proposed in its pull request
- Date: 2026-12-22
- Source: [issue 1798](https://github.com/Forrest-Technologies/droverhand/issues/1798). Amends [0050](0050-a-decision-model-may-pick-screen-actions-from-a-plan.md): an unsure pick no longer always ends the fast lane

## Context

Under ADR 0050 any answer below its floor ended the plan, and the bot's own model read the screen, thought and planned again. That turn takes seconds, where a decision takes a fraction of one. Many of these answers were not wrong, only spread over two or three controls, and the control in question opened a menu or a page that could simply be left again.

## Decision

- **A weak pick may be tried** when it is still the likeliest choice (at least 0.35, and 0.05 ahead of the next), and only when the step needs it: a pick above the usual floor is always preferred.
- **Only what does no harm.** The decision model must put the risk of a lasting effect below 0.25, half of what stops a sure pick. A control with no name, or with a word anywhere in its name that says it sends, saves, deletes, pays or the like, is never guessed. That list is English, and a second line behind the risk answer, not a replacement for it. Text is never typed on a guess. A step marked `commit` never reaches this point.
- **At most three guesses a step.** The step's `expect` decides whether a guess worked, as for any action.
- **The plan can forbid it.** A plan that sets `minimumConfidence` above zero gets no guesses. Zero is the default and asks for nothing.
- **The gate, the budgets and the computer's own checks are unchanged.** A guess is an action like any other and asks for the same permission.

## Alternatives considered

- Lower the floors for every pick. Lost: a sure pick and a guess deserve different limits on risk, and steps sent ahead would inherit the weak floor.
- Ask the decision model a second time. Lost: the same model on the same screen gives the same answer. A picture is new information, and is tried where there is one.
- Always hand back. Lost: it makes the slow model the bottleneck of exactly the screens that need one harmless tap.

## Consequences

- The fast lane will sometimes open the wrong page and have to come back from it, with the plan's action budget as the ceiling.
- The numbers are unmeasured starting values. A decision model that is badly calibrated on risk would be the reason to raise or remove them.
