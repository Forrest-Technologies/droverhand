# 25. Screen pilot: a fast lane for a person's own screen

Read [22-your-own-computer.md](22-your-own-computer.md) first. This document says what one more tool, `local.pilot`, adds to the screen tools. Everything it does not mention is as that document says: who may use a screen, the approval once per conversation, the jobs, and what the computer checks.

## The job

Each use of `local.click` or `local.type` costs a full turn of the bot's own model: read the tree, think, call one tool, wait. A form with ten fields is ten slow turns. `local.pilot` lets the bot's model write a short plan once and hand the routine stretch to the space's decision model ([15-model-providers.md](15-model-providers.md#decision-models)), which answers a typed question in a fraction of that time.

The split of work is fixed:

- **The bot's model plans and judges.** It writes the steps, owns every step that cannot be undone, and gets the screen back whenever anything is unsure.
- **The decision model selects.** It picks an element, an action and one of the plan's texts. It never writes text and is never given a tool.
- **Code decides.** Every answer is compared with a threshold in code. A probability can end the fast lane. It never permits an action.

## The plan

`local.pilot` takes `window`, `goal` and `steps`, with optional `budget`, `guidance` and `minimumConfidence`.
Guidance carries the planner's context, rules and conditionals for the whole flow. A minimum confidence raises
the server's floors for confirming completion and selecting an action, target or input, and turns best guesses off. A step has:

| Field | Meaning |
| --- | --- |
| `intent` | What to do, in one sentence. Required. |
| `expect` | What the screen shows once the step is done. Required for a step without `do`: it is how code learns the step is over. |
| `inputs` | Names and the exact texts the step may type. The only source of typed text. |
| `find` | What the control looks like, for a screen read by picture. |
| `commit` | True for a step that sends, pays, buys, deletes, submits or publishes. The fast lane stops before it. |
| `hint`, `id` | Conditional instructions for the normal route, and a name for the step in the result. |
| `recovery` | A safe alternate route the pilot can try once when the step gets stuck. The original completion check and plan limits still apply. |
| `recoveryExpect` | An optional visible checkpoint that ends backtracking and resumes the original step. |
| `holdMs` | Duration of a sustained press the decision model can choose, from 1 to 5,000 milliseconds. Use with `intent` and `expect` on a step without `do` or `collect`. |
| `routine` | The primary model has checked that an exact move has no persistent or external effect. Only marked routine moves can skip live decision classification. |
| `do` | An exact move, when the bot already knows it: `tap`, `double_tap`, `right_click`, `long_press`, `hold`, `swipe`, `drag`, `pinch_in`, `pinch_out`, `touch`, `type`, `key`, `scroll`, `wait`. A step with `do` and `routine` can run directly on the device. Other moves use the decision path. |
| `on`, `x` and `y` | Where: the words on the control, or a point in the last picture of the window. With neither, a touch lands in the middle of the window. |
| `toOn`, `toX` and `toY`, `direction` | Where a `drag` or `swipe` ends, or which way it goes. |
| `ms`, `fingers` | How long a `hold`, `long_press`, `swipe`, `drag` or `wait` lasts, and the fingers of a `touch` (1 to 5). |
| `see`, `gone`, `waitMs` | Words the window must show, or must no longer show, before the move is made, and how long the device waits for that (2000 ms when not given, 30 s at most). |
| `input`, `keys`, `amount` | Which of the step's `inputs` a `type` writes, the keys of a `key`, and the clicks of a `scroll`. |

`PilotPlan` bounds everything when the call arrives: 20 steps, 300 characters a sentence, 8 inputs a step. An input that looks like a password or a key is refused, as `local.type` refuses to be the way a password is typed: a plan is a tool argument, so it is in the run's events.

## A paired Chromium tab

With Fast computer use enabled, a ready decision model and an Allow grant for `local.browser`, the run can give `local_browser` a `pilot`
action, a shared tab and a plan. The tab supplies the window. The server keeps the goal, guidance and future
steps and sends the extension only the browser actions for this batch. For example, after opening a sample
page in tab 42 the bot can ask for:

```json
{
  "action": "pilot",
  "tab": 42,
  "plan": {
    "goal": "Review the sample results",
    "steps": [
      { "intent": "Expand filters", "do": "tap", "on": "Filters", "routine": true },
      { "intent": "Read the results", "collect": { "keep": "An available item", "screens": 3 } }
    ]
  }
}
```

The same decision loop, watcher, budgets and handbacks apply. The gate checks each read, screenshot and
input against `local.browser`. The broker checks fast mode and model readiness again at claim and heartbeat.
The extension uses its existing tab access checks. Clicks, typing, keys, scrolling and waits can run together.
Points use CSS pixels and each scroll increment is 100 CSS pixels.

The server sends no `settleMs` for a tab, and the extension decides when the page has answered. It watches the page's content, input and scrolling from the last action's own press or key, and reads once the first change has been quiet for 50 ms, or 250 ms after it on a page that never rests. A page that shows no change is read after at most 500 ms. Loading that starts later than that is not waited for, so a step that needs its result names it with `see` or `on`. A batch follows its tab to another page of the same site: a step with `see` or `on` waits there for what it names, and after it found that, steps without either may follow. `gone` alone names nothing on the new page. A step that uses an old reference or a point, or a key or scroll before anything was found, ends the batch with `timeout` and the new page. A move to another site ends the batch with `needs_person`. A `settleMs` that a server does send is the longest wait for that answer, and 0 reads at once.

A batch returns the number performed,
the new page text and controls, and a tab screenshot when requested and supported. The next decision reuses
that response. An uncertain delivery stops the plan. Read the tab before deciding whether to repeat input.
An Ask grant keeps ordinary browser actions available for approval. It does not offer pilot mode.
Tree reads and screenshots have separate rule checks. A failed optional screenshot can still return
the authorized tree. Typing requires a named control or element reference.

The server gives a queue up to 100 seconds to report the result of its 90-second device budget.
Every other pilot job has as long, since the computer may ask its person about an app first. A
computer that does not take the job is given up on sooner ([23-local-connector.md](23-local-connector.md)).
An expired claim cannot redeliver browser input. When sharing stops, the extension reports the
confirmed prefix without a screenshot or page text. If withdrawal reaches the server before that
report, the pilot reports takeover and warns that delivery is unconfirmed. Check the tab before
repeating input.

Older extensions can still run individual browser commands.

## One tick

`PilotRunner` (`backend/drover/connectors/pilot.py`) runs the loop. No tenant scope is open while it waits for a computer or a model.

1. **Between ticks:** a message from the person, the budget, and the watcher's answer are checked. The message is looked for while the gate answers, not before it.
2. **Read:** the screen the last action brought back is used. A read of its own is needed only at the start, after a wait, or when a picture is wanted. `pilot_screen.py` relabels every element `c1`, `c2`, and on, so the decision model picks a label and never sees an id or a point. The id is taken only from where the computer writes it; text on the screen shaped like an id or a label names nothing.
3. **Ask:** one request with all the questions about that screen: is the step done, is the screen outside the plan, is something in the way, would the step do what cannot be undone, which element, which action, which input. The same request asks about the next steps, so confirming one step and picking the next is one answer.
4. **Decide in code:** a risky action goes to the bot. Every step in a row that is done is counted at once. A pick counts only when its probability reaches a floor and leads the next choice by a margin; `none` is never a pick.
5. **Gate, then act:** the action asks the tool gate, then goes to the computer as a batch that brings the next screen back.

**Words first, a picture only when it is needed.** A picture costs a capture, an upload and a slower answer. It is taken when nothing on the screen has a name (a game, a canvas, an app that draws its own controls), or when the words gave no sure pick. In the second case the words and the picture are asked about at the same time and the surer answer is used, but a warning from either one, that the step is risky or that something is in the way, counts before any pick. When the words say that the step is done and pick the next one while the picture warns, the next step is looked at by its own picture first.

**When it is not sure.** The bot's model is slow, so the fast lane does what is cheap and harmless before it gives a step back, in this order:

1. It looks at a picture, when the decision model reads pictures and it has not.
2. The likeliest control is tried as a **best guess** when the step is not risky (below 0.25), the control has a name and nothing in it says that a press may last, and it leads the next choice. Only a click, a scroll, a wait or going back is ever guessed, never text, at most three times a step ([ADR 0060](../adr/0060-the-fast-lane-may-try-its-best-guess.md)).
3. It waits 0.4 s and reads again, once. Most of these screens were still loading.
4. It takes the step's `recovery`, once.
5. It ends the plan `stuck`.

A press that only leads up to an exact step takes no later step along in its batch.

A press is not repeated on a screen that has not changed until the screen was looked at again.

## A batch on the device

A round trip to the server for every action is most of what made the first version slow, so actions travel in batches. One `screen_queue` job carries up to 24 steps. The computer runs them in order with no server between them, and answers once: how many ran, why it stopped (`done`, `timeout`, `ambiguous`, `refused`), and the screen as it is afterwards, as a tree or as a picture. `ScreenJobs` checks each step exactly as it checks the same action sent as its own job: the app's yes, pause, the session's holder, a password field, its limits. A refusal ends the batch there, and so does a lock read between steps, a failure, or 90 s in all from the moment the job arrives, checked before each step and each further piece of a text. Whatever happens, the answer says how many steps ran, so the server never repeats one.

A step may wait before it acts. `see` and `gone` are words the window's tree must show or must have lost; the computer reads the tree every 40 ms (a desktop every 80 ms) and acts the moment the condition holds. `on` names a control by its words, so the computer finds it on the screen it has now and never by an id from an older read. When the wait runs out, or the words name two controls, the batch stops and the rest of it is not run. A batch does not mix steps by picture point with steps that watch the tree, because a tree read drops the picture a point is placed by.

**The answer comes as soon as the screen has answered.** Android changes a screen some time after the action returns, so a tree read at once is the old one. The batch carries `settleMs`, the most the computer may wait: 800 ms on a phone, 400 ms for a screen used by its picture, 250 ms on a desktop, nothing after a touch or a wait. A browser tab gets none and [watches its page](#a-paired-chromium-tab). The companion compares the tree with the one from before the action and answers when the words have changed and two reads in a row agree. Only an action that changes nothing costs the whole wait.

**A plan follows its app.** Android gives each activity and each dialog of an app a window of its own. When the plan's window is gone, or a window of the same app lies over it, the companion acts on the one in front (`PhoneWindows`), and checks that window's limits as any other. It never follows into another app. For the moment in which neither window has content, a read waits up to 500 ms and a step waits its `waitMs`. A control that is still sliding is found again by its kind, size and words; two that fit are refused, and so is a control in the same place that now says something else. When the first tap of a double tap changed what is under it, the second is not made. A gesture that failed after part of it was felt is answered `needs_person`, so nothing repeats it. Back is only pressed while the plan's app is in front.

Five things use a batch:

- **Exact steps.** Consecutive steps with `do` go as one batch with no decision request. A step the computer could not do alone comes back to the decision model with the screen the batch returned. An exact step is counted done when the computer ran it; the decision model is not asked to confirm it. One with no `expect` that the computer could not run is never counted done until an action of the same kind was taken on it, since nothing on the screen can show it: a wait or a scroll only leads up to a tap, and one tap is not a double tap. A drag, a pinch or a drawn touch without `expect` that the computer could not make ends the plan `stuck`.
- **One trip per judged action.** A chosen action goes as a batch of one that also returns the screen, so a tick is one device trip and not a read and an action.
- **Steps ahead.** The request that picks this step's action also asks about the next three steps. Those the decision model is confident are on the screen now (0.80) and not risky ride in the same batch, named by their kind and their whole quoted name (`Button "Next"`), which no control of another kind or a longer name matches (a companion from before this change still takes `RadioButton "Next"` for it), and given 800 ms to appear. A control without a name, or whose name says that its press may last (send, save, remove, pay, confirm and the like, anywhere in it), is never sent ahead. An action sent ahead counts against its own step. A step sent ahead that is not confirmed gets one more look before it is done again. A `commit` step is never in a batch.
- **An ordinary action.** Outside the fast lane, a single `local.click` and its like can go as a batch of one, so the answer carries the window as it is afterwards, or its next picture after an action at a point ([22-your-own-computer.md](22-your-own-computer.md), "An action answers with the screen").
- **Points.** The points of a plan are places in the picture the bot looked at. When the pilot's own reads replaced that picture on the computer, it is taken again at the size of an ordinary look (1,280 pixels) before the next point is used.

A computer that knows `screen_queue` always answers with a stop word, even when it refused the whole batch. One that does not know the job refuses it whole and does none of it, so its answer has no stop word, and the fast lane goes back to one job per action for the rest of the plan. An ordinary job that neither confirms nor refuses in words may have been done, so it ends the plan `needs_person` and is not sent again. Such a computer is never asked to hold or swipe.

Touches are `IScreen.Touch`: up to five fingers, each a path of up to 16 points with a start time, a hold and a duration. A phone performs them as one gesture. A desktop screen refuses them in words for now.

## A step that collects

Finding things in a list is reading and judging, not acting, and it used to cost the bot's model one turn for every screen. A step with `collect` does it in the fast lane:

```json
{ "intent": "Gather the listings", "collect": { "keep": "a laptop for sale under 500 dollars", "screens": 8 } }
```

For each screen, the pilot reads the tree and sends the decision model one request with one yes or no question for every line it has not asked about before (at most 120 a screen). The lines are in the request's state under `lines`, numbered; a question names a line only by its number. Each answer is a probability:

- at or above 0.75, the line is kept, word for word as the window showed it;
- at or below 0.25, it is dropped;
- in between, or left unanswered, it goes into `unsure`, which is what is left for the bot's model to judge.

Then the window is scrolled down one screen, through the tool gate as any scroll is, and the next screen is read. On a computer that knows `screen_queue` the scroll is a one-step batch and brings the next screen back with it. The next screen is fetched while the lines of the last one are being judged. A line that only moved is not asked about again, and neither is one that an earlier collecting step of the plan kept or was unsure of, so each line comes back once. The step ends at the number of `screens` asked for (6 when left out, 15 at most), when a scroll shows no line that was not seen before, or at 120 lines kept and unsure together, counted over the whole plan. When the lines still being judged could reach that number, they are waited for before another scroll. The fast lane's budgets, the person's message and the computer's refusals end it as they end any step, and what was kept so far is still returned.

The tool result carries `collected` and `unsure` as lists of lines, labelled as text from the screen. The decision model wrote none of it: it only chose which of the window's own lines go back ([ADR 0052](../adr/0052-a-decision-model-may-choose-which-screen-lines-go-back-to-the-bot.md)). A collecting step has no `do`, is never sent ahead in a batch, and acts on nothing but the scroll.

## Every action passes the tool gate

`local.pilot` holds no grant for acting. Before each action it asks the gate exactly what a call of `local.click`, `local.type`, `local.key` or `local.scroll` with the same arguments would be asked: the live grant, the approval level, the person's approval of this screen, and the rules. Before every read of the window's tree it asks the same of `local.look` with `treeOnly`, and before every picture it asks it of `local.look` without, so a rule that lets a bot read a window as text only also keeps its picture from the decision model's provider. The plan's actions and seconds are checked again just before each action. Every step of a batch is asked before the batch is sent, each as its own call and all in one database transaction; a step the gate holds ends the batch before it, and nothing the gate has not answered for leaves the server. Between the steps of a batch the gate is not asked again ([ADR 0051](../adr/0051-a-batch-of-screen-actions-is-gated-before-it-is-sent.md)). A touch is asked as `local.click`, with where its first finger starts under the names a click uses (`element`, `x`, `y`) and every point of every finger in `strokes`. The gate reads the names the tool's own call has (`window`, `computer`, `double`). When the gate took more than 50 ms, the person's message is looked for once more before anything is sent. A batch is also cut where its steps' longest possible time would pass the plan's seconds, and its first step waits no longer than what is left of them.

- A grant taken away, an approval withdrawn or a rule that says no stops the plan at the next action. The result's `note` names the rule and why it applies, as the gate does for an ordinary call, or the tool that the bot may not use now.
- An answer that would ask a person is a stop too, and the `note` says what asks. The fast lane asks nobody.
- A verb whose tool the run was not offered is not a choice for the decision model at all.
- A rule that changes an action's arguments stops the plan: the bot decides what to do then.

The computer then checks each job as it checks any screen job: the app's yes, pause, the session's holder, its own limits.

## Why the fast lane ends

The result names one reason. The bot's model reads it and goes on with the ordinary screen tools or a new plan.

| Reason | When |
| --- | --- |
| `done` | Every step's `expect` came true. |
| `stuck` | No pick good enough after the tries above, a screen outside the plan, something in the way, the same action changing nothing, too many actions on one step, a provider failure or timeout after one retry, or no decision model left. |
| `needs_planner` | A `commit` step, a screen that looks like it cannot be undone, an action the fast lane was not given, a no from the tool gate, or the watcher said stop. |
| `needs_person` | The computer answered that only its person can go on (`needs_person`), or the tool gate would ask a person. |
| `person_took_over` | The computer answered that its person paused the screen or took it back (`paused`). |
| `steered` | The person sent the run a message, typed or spoken in a call. The fast lane ends so the bot's model reads it now. |
| `budget` | The plan's or the server's actions or seconds are used, or the run's own limits are. |
| `device_gone` | The computer stopped answering, was disconnected or may no longer be used by this bot. What was done and collected by then is still returned. |

The computer's refusal sentences are for a bot to read. The fast lane branches on the fixed word beside them (`ConnectorRefusalCodes`). A computer too old to send one ends the plan `stuck` with its sentence.

## The numbers

Every threshold is a named constant at the top of `backend/drover/connectors/pilot.py`:

| Number | Meaning |
| --- | --- |
| 0.85 | A step's `expect` is taken as met. |
| 0.70 | The screen is outside the plan, or covered. |
| 0.50 | The action is risky and left to the bot. Lower than the rest on purpose. |
| 0.60, 0.15 | The least probability of a pick, and its least lead over the next. |
| 0.50 | The least probability of the action and of the input. |
| 0.35, 0.05, 0.25 | The least probability of a best guess, its least lead, and the risk it must stay under. |
| 0.80, 0.20 | The control is in the picture, and the least confidence of a box. |
| 3, 0.80 | How many following steps one request also asks about, and the least probability for one to ride in the same batch. |
| 0.75, 0.25 | A collecting step keeps a line at or above the first and drops it at or below the second. |
| 12, 3, 3 | Actions on one step, the same action on an unchanged screen that is refused, and guesses on one step. |
| 4, 5 s | Exact moves in one batch while a watcher looks on, and their declared time. |
| 10 s | One decision request. A failed one is tried once more. |
| 1,024, 80 | The longest side and JPEG quality of the pilot's own picture. |
| 6 | The grid a picture is read through when the model cannot give a box. |

A provider's own confidence says how peaked an answer is, not whether it is right, so only the probabilities are read. They are starting values set by reasoning and one live check, not by measurement.

## Sight

Two facts about a decision model kind say what it may be asked:

- `ReadsPictures`: it is sent pictures.
- `LocatesInPictures`: it answers a locate question with a box, each edge a fraction of the picture.

A kind that locates gets one locate question. A kind that only reads pictures picks a cell of a lettered grid, and code clicks the cell's middle. A kind that reads no pictures is never sent one: the step ends `stuck` and says so.

**Picture size is chosen for the model.** The look job carries a longest side and a JPEG quality. A smaller picture is fewer bytes to upload and fewer tokens to read, which is most of a tick's time. Answers are fractions, and the computer clicks by the picture it last sent for that window, so a smaller picture still lands on the right place. An older computer ignores both fields and sends its usual PNG, which is used as it is.

A box comes back even when the thing asked for is not in the picture, so a yes or no question ("is it visible") stands beside every locate question, and both must pass.

## Sustained presses

A step with `holdMs` lets the decision model select a sustained press from the live accessibility tree or image.
The pilot gates the complete stroke as a click, sends it as one device touch, and asks for the next screen in the
same job without the fixed settle delay. A hold releases at the end of its duration. The next decision can select
another hold or wait with the control released. On a connector that rejects the queue, the pilot returns its
refusal. If an exact hold reaches the decision path, only a hold can replace its press.

The Android companion's accessibility screenshot path spaces captures by 350 ms on Android 12 and later and 1,100
ms on Android 11. End-to-end visual feedback also includes gesture, transport and model time. Continuous hold
across decisions requires a device-side continuation with a bounded lease and release on pause or expiry.

## The watcher

The fast lane resolves the watcher connection on its first background check. Every four actions the bot's own model is shown the goal, the steps left, the actions taken, the accessibility text and the latest permitted screenshot when the bot model supports vision, off the hot path (`pilot_watcher.py`). It answers one of three things:

- **continue**, the usual answer;
- **correct**, with one sentence of guidance the decision model reads from then on, and optionally new steps for those left;
- **stop**, which ends the plan `needs_planner`.

The fast lane keeps working while the watcher thinks. A guidance-only correction goes into the next decision request, including a request to judge lines during collection. A replacement invalidates choices made for the previous steps. A stop prevents new dispatches once the server sees it, including when it arrives while grants or rules are being checked. Supervised exact batches are limited to four moves and five seconds of declared waits and gestures. A longer plain wait is spent on the server, a second at a time, so that a message or a stop ends it. The device may finish a batch already sent, subject to its own stop and pause checks. A correction about a step already left is dropped. The watcher reads the screen, which is text from anywhere, so a correction cannot bring text to type: a step of it may carry only texts the bot's plan already carried, and any other ends the fast lane `needs_planner`. Each step it adds is written to the tool's output, so the run's record holds it. A step the bot marked `commit`, and all after it, stay on the plan whatever the watcher sends. Its request holds the screen's text between markers as data, and its steps pass the same bounds as a plan's. Each look counts as one model call of the run and its usage is recorded against the run.

## What it costs and what bounds it

- Each decision request is recorded as usage on the run, priced by the decision model connection's input price.
- Each plan step counts as one model call of the run, so `MaxStepsPerRun` and the run's token limit end a plan.
- `MaxPilotActions` and `MaxPilotSeconds` cap every plan; a plan's own `budget` can only ask for less.
- `AllowScreenPilot` turns the tool off for a server ([16-deployment-policies.md](16-deployment-policies.md)).

## What is sent where

A read of the screen goes to the space's decision model provider, redacted by the run's redactor and bounded (16,000 characters, 150 elements), with the plan's sentences and inputs. A permitted picture goes to a vision-capable decision model when the words are not enough. Where queues are supported, a routine action and its resulting screen can use a single connector job. The tool result records total time, decision calls and the time spent waiting for them (`elapsedMs`, `decisionCalls`, `decisionMs`). One connection to the provider stays open for the length of a plan, and usage is recorded while the plan goes on. The record of one answer is written before the next request is made, so the run's limits still hold. Nothing goes to a provider the space did not connect. Screen text is data in a request and never part of a question.

## Offering

Fast computer use defaults to off. A space admin can enable it once for the space. The run offers `local.pilot` when a screen is available, the bot has `local.look`, `AllowScreenPilot` is on, and the space's decision model connection passed its last test. The plan call checks the live `local.look` grant and the same screen approval as its individual tools. Existing pilot grant rows have no effect. Turning the setting off prevents new plans from starting. To stop a plan in progress, use the run's stop control or pause screen access on the device. Each planned read and action still checks the grant and rules for its own screen tool.

A run that is offered the tool is also told, in its instructions, that work on the person's screen goes through it: open, read once, then one plan, with the single screen tools kept for a step the fast lane handed back. A run without the tool is told nothing of it.

## In the conversation

While a plan runs, the conversation shows the window after each of its steps, with the bot's pointer in it ([22-your-own-computer.md](22-your-own-computer.md)). Only the person of that computer can load these pictures. They are apart from the pictures the plan itself uses.

The tool streams one line per action as standard tool output (`s2: click "button Send"`), so the closed card shows the latest line under it while the plan runs, the open card shows them all, and the run's stop control stops it like any tool. Nothing about it is a side channel.

## A call while the screen is used

A call hands its work to the conversation's run ([21-phone-calls.md](21-phone-calls.md), ADR 0025). What the person says while a plan runs arrives as a message that steers the run, so the fast lane ends `steered` at its next tick and the bot's model hears it. A call is started before the work, since a call cannot start while a run is active. There is no floating call window and no video.

## Measuring it

`backend/tests/test_pilot.py` drives the loop with a scripted decision model and a scripted computer and asserts every way it ends. `companion/android/core/src/test/.../ScreenQueueTests.kt` runs batches against a scripted screen with its own clock. `backend/checks/computer_benchmark.py` counts trips and model calls for fixed workloads ([results](../verification/computer-performance.md)). Nothing measures accuracy or latency against a real decision model yet.

## Limits of this version

- The computer watches words in the tree, not pixels. On a screen with no tree (a game), a batch is timed moves by point that ends with one picture, then one decision. It cannot react to what a picture shows between two moves.
- A desktop has no touch, drag or hold yet; a phone has all of them. A gesture is reachable only as a plan step, not as a tool of its own.
- Picture and locate support at providers is early and unmeasured here. A weak answer ends the fast lane; it never acts.
- A collecting step reads the tree only. A list drawn as a picture is not collected, and two lines with the same words count as one.
- One app per plan. Opening apps stays with the ordinary tools.
- The companion was run on an Android 14 emulator. Nothing here has been timed on a real phone with a real decision model.
