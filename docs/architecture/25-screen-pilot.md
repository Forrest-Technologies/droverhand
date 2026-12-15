# 25. Screen pilot: a fast lane for a person's own screen

Read [22-your-own-computer.md](22-your-own-computer.md) first. This document says what one more tool, `local.pilot`, adds to the screen tools. Everything it does not mention is as that document says: who may use a screen, the approval once per conversation, the jobs, and what the computer checks.

## The job

Each use of `local.click` or `local.type` costs a full turn of the bot's own model: read the tree, think, call one tool, wait. A form with ten fields is ten slow turns. `local.pilot` lets the bot's model write a short plan once and hand the routine stretch to the space's decision model ([15-model-providers.md](15-model-providers.md#decision-models)), which answers a typed question in a fraction of that time.

The split of work is fixed:

- **The bot's model plans and judges.** It writes the steps, owns every step that cannot be undone, and gets the screen back whenever anything is unsure.
- **The decision model selects.** It picks an element, an action and one of the plan's texts. It never writes text and is never given a tool.
- **Code decides.** Every answer is compared with a threshold in code. A probability can end the fast lane. It never permits an action.

## The plan

`local.pilot` takes `window`, `goal`, `steps` and an optional `budget`. A step has:

| Field | Meaning |
| --- | --- |
| `intent` | What to do, in one sentence. Required. |
| `expect` | What the screen shows once the step is done. Required: it is how code learns the step is over. |
| `inputs` | Names and the exact texts the step may type. The only source of typed text. |
| `find` | What the control looks like, for a screen read by picture. |
| `commit` | True for a step that sends, pays, buys, deletes, submits or publishes. The fast lane stops before it. |
| `hint`, `id` | A note for the decision model, and a name for the step in the result. |

`PilotPlan` bounds everything when the call arrives: 20 steps, 300 characters a sentence, 8 inputs a step. An input that looks like a password or a key is refused, as `local.type` refuses to be the way a password is typed: a plan is a tool argument, so it is in the run's events.

## One tick

`ScreenPilot` (`Drover.Engine`) runs the loop. No tenant scope is open while it waits for a computer or a model.

1. **Between ticks:** a message from the person, the budget, and the watcher's answer are checked.
2. **Read:** one tree-only `screen.look` job. `PilotScreen` relabels every element `c1`, `c2`, and on, so the decision model picks a label and never sees an id or a point. The id is taken only from where the computer writes it; text on the screen shaped like an id or a label names nothing.
3. **Ask:** one request with all the questions about that read: is the step done, is the screen outside the plan, is something in the way, would the step do what cannot be undone, which element, which action, which input.
4. **Decide in code:** a risky screen goes to the bot. A step that is done moves on without another read. A pick counts only when its probability reaches a floor and leads the next choice by a margin; `none` is never a pick.
5. **Gate, then act:** the action asks the tool gate, then goes to the computer as one ordinary screen job.

When the tree names no usable element (a game, a canvas, an app that draws its own controls), the tick is done **by sight**: one picture, and the decision model says whether the step's control is in it and where. Code clicks the middle of that place.

## Every action passes the tool gate

`local.pilot` holds no grant for acting. Before each action it asks the gate (`BuiltinToolCall.GateFor`) exactly what a call of `local.click`, `local.type`, `local.key` or `local.scroll` with the same arguments would be asked: the live grant, the approval level, the person's approval of this screen, and the rules. Before every read of the window's tree it asks the same of `local.look` with `treeOnly`, and before every picture it asks it of `local.look` without, so a rule that lets a bot read a window as text only also keeps its picture from the decision model's provider. The plan's actions and seconds are checked again just before each action.

- A grant taken away, an approval withdrawn or a rule that says no stops the plan at the next action, in the gate's own words.
- An answer that would ask a person is a stop too. The fast lane asks nobody.
- A verb whose tool the run was not offered is not a choice for the decision model at all.
- A rule that changes an action's arguments stops the plan: the bot decides what to do then.

The computer then checks each job as it checks any screen job: the app's yes, pause, the session's holder, its own limits.

## Why the fast lane ends

The result names one reason. The bot's model reads it and goes on with the ordinary screen tools or a new plan.

| Reason | When |
| --- | --- |
| `done` | Every step's `expect` came true. |
| `stuck` | An unsure answer, a screen outside the plan, something in the way, the same action changing nothing, too many actions on one step, a provider failure or timeout, or no decision model left. |
| `needs_planner` | A `commit` step, a screen that looks like it cannot be undone, an action the fast lane was not given, a no from the tool gate, or the watcher said stop. |
| `needs_person` | The computer answered that only its person can go on (`needs_person`). |
| `person_took_over` | The computer answered that its person paused the screen or took it back (`paused`). |
| `steered` | The person sent the run a message, typed or spoken in a call. The fast lane ends so the bot's model reads it now. |
| `budget` | The plan's or the server's actions or seconds are used, or the run's own limits are. |
| `device_gone` | The computer stopped answering. |

The computer's refusal sentences are for a bot to read. The fast lane branches on the fixed word beside them (`ConnectorRefusalCodes`). A computer too old to send one ends the plan `stuck` with its sentence.

## The numbers

`PilotOptions` holds every threshold, bound under `Drover:Pilot` in the server's configuration:

| Setting | Default | Meaning |
| --- | --- | --- |
| `Done` | 0.85 | A step's `expect` is taken as met. |
| `Trouble` | 0.70 | The screen is outside the plan, or covered. |
| `Risky` | 0.50 | The step is left to the bot. Lower than the rest on purpose. |
| `Target`, `Margin` | 0.60, 0.15 | The least probability of a pick, and its least lead over the next. |
| `Verb` | 0.50 | The least probability of the action and of the input. |
| `Seen`, `Box` | 0.80, 0.20 | The control is in the picture, and the least confidence of a box. |
| `StepActions`, `Repeats` | 12, 3 | Actions on one step, and the same action on an unchanged screen. |
| `WatchEvery`, `WatchTimeout` | 8, 30 s | How often the watcher looks, and how long it may take. Zero turns it off. |
| `DecisionTimeout` | 10 s | One decision request. |
| `PictureSide`, `PictureQuality` | 1024, 80 | The picture asked of the computer. |
| `GridSide` | 6 | The grid a picture is read through when the model cannot give a box. |

A provider's own confidence says how peaked an answer is, not whether it is right, so only the probabilities are read. The defaults are starting values set by reasoning and one live check, not by measurement. They are configuration, so a server can change them without a build.

## Sight

Two facts about a decision model kind say what it may be asked (`IDecisionModelProvider`):

- `ReadsPictures`: it is sent pictures.
- `LocatesInPictures`: it answers a locate question with a box, each edge a fraction of the picture.

A kind that locates gets one locate question. A kind that only reads pictures picks a cell of a lettered grid, and code clicks the cell's middle. A kind that reads no pictures is never sent one: the step ends `stuck` and says so.

**Picture size is chosen for the model.** The look job carries a longest side and a JPEG quality. A smaller picture is fewer bytes to upload and fewer tokens to read, which is most of a tick's time. Answers are fractions, and the computer clicks by the picture it last sent for that window, so a smaller picture still lands on the right place. An older computer ignores both fields and sends its usual PNG, which is used as it is.

A box comes back even when the thing asked for is not in the picture, so a yes or no question ("is it visible") stands beside every locate question, and both must pass.

## The watcher

Every `WatchEvery` actions the bot's own model is shown the goal, the steps left, the actions taken and the screen as text, off the hot path (`PilotWatcher`). It answers one of three things:

- **continue**, the usual answer;
- **correct**, with one sentence of guidance the decision model reads from then on, and optionally new steps for those left;
- **stop**, which ends the plan `needs_planner`.

The fast lane does not wait for it. A stop is taken whenever it arrives; a correction about a step already left is dropped. The watcher reads the screen, which is text from anywhere, so a correction cannot bring text to type: a step of it may carry only texts the bot's plan already carried, and any other ends the fast lane `needs_planner`. Each step it adds is written to the tool's output, so the run's record holds it. A step the bot marked `commit`, and all after it, stay on the plan whatever the watcher sends. Its request holds the screen's text between markers as data, and its steps pass the same bounds as a plan's. Each look counts as one model call of the run and its usage is recorded against the run.

## What it costs and what bounds it

- Each decision request is recorded as usage on the run, priced by the decision model connection's input price.
- Each plan step counts as one model call of the run, so `MaxStepsPerRun` and the run's token limit end a plan.
- `MaxPilotActions` and `MaxPilotSeconds` cap every plan; a plan's own `budget` can only ask for less.
- `AllowScreenPilot` turns the tool off for a server ([16-deployment-policies.md](16-deployment-policies.md)).

## What is sent where

A read of the screen goes to the space's decision model provider, redacted by the run's redactor and bounded (16,000 characters, 150 elements), with the plan's sentences and inputs. A picture goes there only on a tick by sight. Nothing goes to a provider the space did not connect. Screen text is data in a request and never part of a question.

## Offering

`RunExecutor` offers `local.pilot` when the screen tools are offered, the bot holds its grant, `AllowScreenPilot` is on, and the space's decision model connection passed its last test. It is a screen tool in every rule about who may use a screen (`LocalScreenTools.IsScreenTool`): the same approval, the same person. It is not one of the ten in `LocalScreenTools.Names`, which are always offered together.

## In the conversation

The tool streams one line per action as standard tool output (`s2: click "button Send"`), so the closed card shows the latest line under it while the plan runs, the open card shows them all, and the run's stop control stops it like any tool. Nothing about it is a side channel.

## A call while the screen is used

A call hands its work to the conversation's run ([21-phone-calls.md](21-phone-calls.md), ADR 0025). What the person says while a plan runs arrives as a message that steers the run, so the fast lane ends `steered` at its next tick and the bot's model hears it. A call is started before the work, since a call cannot start while a run is active. There is no floating call window and no video.

## Measuring it

`tests/Drover.Engine.Tests/Connectors/ScreenPilotTests.cs` drives the loop with a scripted decision model and a scripted device and asserts every way it ends. Nothing measures accuracy or latency against a real decision model yet: a replay bench over recorded screens, with an owner-only live variant across picture sizes, is not built.

## Limits of this version

- Sight works at one picture per decision. Menus, forms and turn-based screens, not fast action.
- Picture and locate support at providers is early and unmeasured here. A weak answer ends the fast lane; it never acts.
- One window per plan. Drag, right click, key chords and opening apps stay with the ordinary tools.
