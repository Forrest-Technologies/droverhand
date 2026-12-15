# 0050. A decision model may pick screen actions from a bot's plan, and every action still passes the tool gate

- Status: Proposed in its pull request
- Date: 2026-12-15
- Source: [issue 1798](https://github.com/Forrest-Technologies/droverhand/issues/1798). Amends [0026](0026-a-decision-model-may-judge-a-rule-and-it-only-narrows.md): a decision model is no longer asked only about rules

## Context

ADR 0026 gave a space a decision model for one job: judging a rule written as a sentence, where its answer only narrows. On a person's own screen ([22-your-own-computer.md](../architecture/22-your-own-computer.md)) a bot's model spends a full turn on every click, although most clicks in a form or a menu need no reasoning, only a selection among what the screen shows. A decision model answers a typed selection in a fraction of the time.

Using it there is a different kind of use from 0026: its answer now leads to an action. That needs its own decision.

## Decision

- A bot's model may hand a **plan** for one window to the space's decision model through one tool, `local.pilot` ([25-screen-pilot.md](../architecture/25-screen-pilot.md)). The decision model then picks, tick by tick, an element, an action and one of the plan's texts.
- **It selects and never writes.** Typed text comes only from the plan. `IDecisionModel` stays a typed-answer interface: it gains pictures in the state and one more typed answer, a box in a picture. It still writes no text and is never given a tool.
- **Its answer permits nothing.** Every action asks the tool gate as a single call of the screen tool it stands for would, with the same arguments: live grant, approval level, the person's approval, rules. The computer checks each job as before. A probability is compared with thresholds in code and can only end the fast lane.
- **The bot keeps what matters.** A step marked `commit`, a screen that looks like it cannot be undone, and anything unsure go back to the bot's model. The fast lane asks no person; where a person would be asked, it stops.
- **The bot's model can re-aim it.** A watcher call to the bot's own model may add guidance, replace the steps left, or stop the plan. It cannot remove a step the bot marked `commit`, and it cannot add text to type: a corrected step carries only texts the plan already held.
- **A deployment may turn it off** (`AllowScreenPilot`), and caps its actions and seconds. It is off in the hosted preset until the owner has reviewed it, as judged rules are.

What 0026 says of judged rules is unchanged: a judgment only narrows.

## Alternatives considered

- A new socket between server and device with the decision loop on it. Lost: each read and action as an ordinary screen job keeps every device-side check authoritative, works with devices already installed, and adds no second path to keep safe.
- Let the tool's own grant cover its actions. Lost: a plan would then be a way around a grant, an approval or a rule on `local.click`.
- Run the decision model on the device. Lost for now: the space's connection and its key live on the server, and a device-side model is a separate product decision.
- Let the decision model type free text. Lost: it cannot write, by design, and text chosen by a small model from screen content is the injection path this design closes.

## What would reopen it

Evidence that plans are used to get past a rule or an approval, that screen content can steer the decision model into an action a person would not expect, or measured accuracy too low for the fast lane to save turns.
