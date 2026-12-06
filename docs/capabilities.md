# Capabilities

One row per capability. The first column is the `area:` label every open issue carries. The link in the last column lists the open issues for that capability as GitHub shows them now.

This page holds no status of its own, so it cannot go stale: the link is the status. A capability is not described as finished, complete or as good as it can be while its link shows an open issue (`AGENTS.md` section 13a). The sentence in the middle column says what works today in the area. It is not a statement that nothing is left.

To see the same list with priority, complexity, recent closes and the open pull requests that mention it, run `scripts/area-status.sh <area>`.

| Area | What works today | Open work |
| --- | --- | --- |
| computers | A bot with a sandbox runs commands, reads and writes files and, where the sandbox has a screen, uses it and hands it over to a person. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+computers%22) |
| routines | A routine runs a bot's prompt on a cron schedule in a time zone, in a new conversation or the last one. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+routines%22) |
| voice | A bot can place and check outbound phone calls through a connected phone provider, and a bot can have a live avatar face on a call. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+voice%22) |
| group chats | A bot can hand work to a bot below it, and a message can mention another bot so it answers with its own grants. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+group+chats%22) |
| pages | A bot can show a stored card in the conversation, and HTML a bot writes can open on a separate preview domain. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+pages%22) |
| tools | A person connects an MCP server with no authentication, a header or a sign-in and grants its tools to a bot, and the tool gate checks the grant on every call. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+tools%22) |
| memory | A bot keeps notes per person that can be read, edited, forgotten and restored, and an operator can connect a memory service. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+memory%22) |
| apps | The browser and Android apps share one client, and Android takes shared text, links, pictures and documents. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+apps%22) |
| install | `docker compose up --build` starts a server, and a signed Android preview APK is on the releases page. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+install%22) |
| settings | A person signs in, connects a model during setup and sets appearance, and an operator sets server limits. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+settings%22) |
| models | A person connects a provider by key or sign-in, sets fallback models and sees cost per run and per bot. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+models%22) |
| security | Each space's data is separated by PostgreSQL row-level security, grants narrow down the bot tree, and stored credentials are encrypted. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+security%22) |

## Adding or changing a row

- A new area needs a new `area:` label, an entry in `scripts/area-status.sh`, an option in the Area list of `.github/ISSUE_TEMPLATE/task.yml`, and a row here.
- Change the middle column only to match what the code does today. Do not put counts, percentages or status words here.
