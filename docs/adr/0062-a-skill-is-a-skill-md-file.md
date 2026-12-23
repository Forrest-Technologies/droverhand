# 0062. A skill is a SKILL.md file, loaded through DroverHand's own tool

- Status: Proposed in its pull request
- Date: 2026-12-22
- Source: [issue 153](https://github.com/Forrest-Technologies/droverhand/issues/153). Amends [0023](0023-extensions-add-what-a-space-can-pick-up.md): the `skill` part of an extension moves from issue 153 to [issue 1298](https://github.com/Forrest-Technologies/droverhand/issues/1298)

## Context

A person who wants several bots to follow the same procedure pastes it into each bot's instructions, where every run pays to read it. A skill is a named how-to with one line saying when to use it. The bot always sees the name and that line, and reads the steps only when the work calls for them.

[Agent Skills](https://agentskills.io/specification) is an open standard for exactly this: a folder with a `SKILL.md`, which is YAML frontmatter and a Markdown body. The agent framework ships a `SkillsProvider` that serves such files to a model.

That provider was tried against `AgentRuntime` with a scripted model (`agent-framework-core` 1.29.0):

- It adds its tools from a context provider, so they never reach `ToolGate`. A `load_skill` call comes back as `The tool is not available to this run.`
- With one skill that is only text, it still sends the model three tools, two of them for files and scripts the skill does not have. No option leaves them out.
- Its inline skill gives the model generated XML, not the file.

## Decision

- **The `SKILL.md` is what is stored.** `skills.document` holds the whole file. The name and description columns are copies taken from it on every save, for listing and lookup, and are never edited on their own.
- **The file stays standard.** An edit replaces the name, the description and the steps, and keeps every other frontmatter value. DroverHand's own facts (which bots have the skill, where it came from, its trust, its history) are rows, not frontmatter. A later feature that needs a portable setting inside the file uses the standard's `metadata` map, with keys starting `droverhand.`. None exists today.
- **`allowed-tools` grants nothing.** The value is kept in the file and never read.
- **DroverHand loads skills through its own tool.** `skill_load` stands beside `tools_find` and `tools_use`. It returns the stored file unchanged, only while the skill is on for the run's own bot, and needs no approval: a person wrote the skill and switched it on. The framework's file reader is used in tests, as an independent check that the downloaded folder is standard.
- **`@skill-name` is a structured reference,** like `@bot` and `@#conversation`. The server never searches a message for names. The reference stores the file as it was when the message was sent.
- **Extensions do not carry skills yet.** ADR 0023 gave that part to issue 153. Those skills come from outside the space and need the review step that issue 1298 builds, so the part is added there. Until then a file with a `skill` part is still refused by name.

## Alternatives considered

- Keep the name, description and steps as columns and write a `SKILL.md` on export. Lost: anything DroverHand has no column for is dropped on the way in, and there would be two forms that can disagree.
- Use the framework's `SkillsProvider`. Lost for the reasons above. Letting its tools past the gate would weaken the gate for every tool.
- Put the steps of every skill in the instructions. Lost: that is the cost skills exist to remove.
- Find `@name` in the text on the server. Lost: a pasted log or a quoted message could then hand a bot steps nobody chose.

## Consequences

- A second tool passes the gate without a grant. It reads one table, for one bot, and calls nothing. [04-tenancy-and-permissions.md](../architecture/04-tenancy-and-permissions.md) names the exception.
- Skill text a person in the space wrote enters the instructions of a run. A skill from anywhere else must not, and that includes its description. Issues 166 and 1298 have to settle how such text is shown to a model before they add another `source`; until then a check constraint on the table allows only `person`.
- YAML comments in the frontmatter are lost on an edit, because the values are read and written back.

## Reopen when

The framework lets a host supply the loading tool or gate its own, or the standard changes what a reader must accept.
