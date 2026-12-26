# 0071. An approval for fifteen minutes outlasts the screen it was given for

- Status: Accepted
- Date: 2026-12-26
- Source: owner decision, 2026-12-26, after a review of computer use.
- Extends [0063](0063-windows-gets-a-native-app-with-desktop-control.md) and [0064](0064-the-mac-app-controls-the-computer-itself.md).

## Context

In a private chat a person can approve a screen action for fifteen minutes in the same run. A tainted run could not use that approval, because a bot that has read untrusted text may be steered by it. But every answer of a screen tool is untrusted text, the answer of the approved click included. So the first click ended the approval it was given for, and a bot that had looked at the window first was never offered one.

## Decision

**The screen a person approved does not end their approval.** A run tainted only by answers of that computer's own screen tools keeps the option and the approval. These tools are `local.windows`, `local.look`, `local.show`, `local.click`, `local.type`, `local.key`, `local.scroll`, `local.open` and `local.pilot`.

**Anything else does.** A web page, a file, a command, the clipboard, a notification, another tool or bot, a paired browser and the screen of another computer each bring the question back for the rest of the run, whether they came before or after the screen.

**The run stays tainted for every other rule.** `runs.tainted_by_screen` names the one computer whose screen is all that tainted the run. It is null for anything else, and for runs from before this decision. A database trigger clears it when a statement marks the run and names no screen, so a new place that sets the mark ends the approval unless it says otherwise.

All other conditions stay: the same run, person, computer and tool, a private chat, no rule that asks, no forced review, and fifteen minutes from the person's answer that never get longer.

## Risk

Text on the approved screen can steer what the bot does with the approved tool for up to fifteen minutes. A page or a message that is open there can ask for a click, and the bot may make it without a question. The person chose that computer, sees it, and can stop the run or pause the computer. The computer still asks about each app, and its own limits still hold.

## Alternatives

- **Keep the question for every action.** Safest, and the option then did nothing.
- **Never let taint end the approval.** Text from a web page could then act on the person's computer.
- **Change every statement that marks a run.** One that is forgotten would keep an approval it should end.
