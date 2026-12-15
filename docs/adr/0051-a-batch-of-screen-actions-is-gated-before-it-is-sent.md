# 0051. A batch of screen actions is gated before it is sent, and the device runs it without asking again

- Status: Proposed in its pull request
- Date: 2026-12-15
- Source: [issue 1800](https://github.com/Forrest-Technologies/droverhand/issues/1800). Amends [0050](0050-a-decision-model-may-pick-screen-actions-from-a-plan.md): the gate answers for every action before a batch leaves the server, not between two actions of it

## Context

ADR 0050 sent every action of a plan as its own screen job, each asked of the tool gate just before it went. Used on a real phone, that was far slower than a person: every action cost a read job, a decision request and an action job, each a round trip between the server and the device. The decision itself takes a fraction of a second. The trips are the time.

Much of a plan needs no decision at all. The bot's model often knows the exact move ("tap Play", "hold the right side for two seconds", "when Continue shows, tap it"), and a device can wait for words on its own screen far faster than a server can poll it.

## Decision

- **One job may carry several steps** (`screen_queue`, up to 24). The device runs them in order and answers once, with the screen as it is afterwards.
- **The gate answers for every step before the batch is sent.** Each step is asked as the single call of the screen tool it stands for, with its own arguments, exactly as 0050 asks one action. A step the gate holds, would ask a person about, or would change, ends the batch before it. Nothing the gate has not answered for leaves the server.
- **Between the steps of a batch the gate is not asked again.** A grant or approval withdrawn while a batch runs takes effect at the next batch. A batch is bounded (24 steps, 30 s a wait, and no step starts after 90 s), so that window is short and has a ceiling. The plan's action and second budgets are counted before the batch and cap its size.
- **A touch is asked as a click.** A grant of `local.click` therefore covers long presses, swipes, drags and pinches in a plan. A rule that reads a click's `element`, `x` or `y` sees where the first finger starts; the rest is in `strokes`.
- **The device still checks every step itself**, as it checks the same action sent alone: the app's yes, pause, the session's holder, password fields, its limits. A person who pauses the screen stops a batch at once, wherever the server is.
- **A step may wait for the screen** (`see`, `gone`, a control named by its words) for a stated number of milliseconds. When the wait runs out, or the words name more than one control, the batch stops and the server decides again. The device matches words and never interprets them.
- **A plan step may be an exact move**, including touches a hand makes: long press, hold, swipe, drag, pinch, several fingers. Typed text still comes only from the plan's inputs. A `commit` step is never in a batch.

## Alternatives considered

- Keep one job per action and make each faster. Lost: the floor is two round trips per action, which no tuning removes.
- Ask the gate from the device between steps. Lost: it puts a server round trip back between every two actions, which is the cost this removes.
- Let the device run a small model. Lost for the reason in 0050: the space's connection and key live on the server.
- Conditions on pixels as well as words. Deferred: matching a picture on the device is a larger design, and words in the tree cover forms, menus and dialogs.

## What would reopen it

A case where a withdrawn grant or approval mattered within one batch, evidence that screen text can steer a `see` or `on` match into an action a person would not expect, or a need for picture conditions on the device.
