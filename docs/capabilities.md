# Capabilities

Find the area that matches what you want to do. Each link opens the tracker filtered to that area. See the [self-hosting guide](self-hosting.md) for setup, the [roadmap](../ROADMAP.md) for direction and the [architecture guide](architecture/README.md) for implementation details.

| Area | What you can do | Open work |
| --- | --- | --- |
| apps | Use Chats, Projects and Crew in the browser or a native app. The shared React and React Native client has hosts for Android, iOS, macOS, Windows and Linux. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+apps%22) |
| boards | Plan shared project work with people and bots. See the [board design](architecture/26-project-boards.md). | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+boards%22) |
| install | Build the Python server and browser app from source with Compose. Use the setup code from the server log to create the first account. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+install%22) |
| settings | Change appearance and chat preferences, switch spaces, review space usage and check the server policy in Settings. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+settings%22) |
| models | Connect a model with a key or supported sign-in. Pick a model for a bot, set fallback models and review usage. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+models%22) |
| tools | Connect a tool server and choose which tools a bot may use. The server checks each call against the effective grant, rules and approval requirements. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+tools%22) |
| computers | Give a bot a sandbox for commands and files, or pair a computer and choose what to share. Screen access depends on the computer and its permissions. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+computers%22) |
| memory | Review, edit or forget the notes a bot keeps for you. Project instructions give chats in a project shared context. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+memory%22) |
| pages | Organize knowledge pages, follow their links and search them. A bot can also show a card in a conversation. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+pages%22) |
| group chats | See who wrote each message in a shared chat. A bot can delegate work to a bot below it, which uses its own grants. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+group+chats%22) |
| routines | Schedule a prompt in a chosen time zone or trigger a routine with a webhook. Review deliveries and pause the routine when needed. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+routines%22) |
| voice | On supported devices, dictate a message, hear a reply or start a live call. Outbound phone calls require a connected provider and tool access. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+voice%22) |
| security | Database policies isolate tenant data. Administrators can grant connected tools directly to a bot. Inherited access can only narrow, and the vault protects stored credentials. | [Open issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is:issue+is:open+label:%22area:+security%22) |

## Following an area

From the repository root, run `scripts/area-status.sh apps` or `scripts/area-status.sh "group chats"` to see priorities, recent closures and related pull requests.

Keep one row per area. When adding an area, update the tracker label, [Task form](../.github/ISSUE_TEMPLATE/task.yml) and [area report](../scripts/area-status.sh) together. Keep counts and progress in the tracker.
