# 0068. One bot leads for each person, and their bots share what they know

- Status: Accepted
- Date: 2026-12-25
- Issue: [#2089](https://github.com/Forrest-Technologies/droverhand/issues/2089), part of [#1254](https://github.com/Forrest-Technologies/droverhand/issues/1254)

## Context

Every bot a person wrote to kept its own game plan and initiative settings, ran its own planning passes and sent its own messages. Three bots could raise the same email three times, each on its own budget. A plan was deleted with its bot, although it described the person's work and not the bot's.

A person sees one crew. They expect one of them to say what is about to be missed, and they expect it to know what they told the others.

## Decision

**One lead.** Thinking ahead is a role on a normal bot. Each person has at most one lead in a space, held in `person_initiative.lead_bot_id`. The primary key is the space and the person, so the database refuses a second lead. The first bot the person writes to in private takes the role. They can move it, and it moves by itself when the lead is paused, removed or no longer allowed to take initiative. The bot that takes over says so once.

**The settings and the plan belong to the person.** They live in `person_initiative` and `person_plans`, both readable only by that person. Moving or deleting a bot changes neither. A plan entry records the bot that wrote it.

**Awareness is shared across one person's own bots.** What one of their bots learned in private may reach another of their bots in the same space, by default. The person can make any bot except their lead private. Notes stay with the bot that keeps them. Nothing here crosses to another person, another space or a shared conversation: every row carries the space and the person, and the row policies compare both.

**Grants do not move.** The lead gets no access from the role. It keeps its own grants and tools, and what it needs from a tool it does not have it asks of a bot that does.

Skill reviews look at one bot's own conversations and stay with that bot.

## Alternatives

- Keep one plan and one set of settings per bot, and drop repeats when a message is sent. Rejected: each bot still spends a pass on the same change, and the person still edits the same choices many times.
- Add a hidden system bot that thinks for everyone. Rejected: it would need grants of its own or a way past them, and the person could not see or remove it.
- Keep each bot's awareness apart unless the person joins them. Rejected: the default would miss most of what the feature is for. A person who wants a bot kept apart can make it private.

## Consequences

- One change starts at most one planning pass for a person, whatever number of bots they use, and one daily budget covers it.
- Bots a person uses can now see entries another of their bots wrote in the plan. An entry from an untrusted source keeps its taint wherever it is read.
- The routes under `/bots/{bot}/initiative` and `/bots/{bot}/plan` stay in the v1 contract for installed apps and answer from the person's rows. New clients use `/spaces/{space}/me/initiative` and `/spaces/{space}/me/plan`.
- The upgrade keeps the settings of the bot with the newest private conversation among those not off, merges every plan without dropping an entry, joins the muted topics, and stops if an entry would be lost. Messages that a turned-off bot still held are dropped, since they would never have been sent.
- What is open for a person is one row for each matter in `awareness_items`, so it can carry evidence, who owes it and when to look again. Goals and ideas stay in `person_plans`.
