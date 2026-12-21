# Migration register

This register compares the old .NET product with the React clients and the Python server. Brian, Steven and contributors can use it to see what is left and take a separate piece of work.

It is a dated audit, not a tracker. [GitHub Issues](https://github.com/Forrest-Technologies/droverhand/issues) hold status and ownership. If this page and an issue disagree, trust the issue and correct the register.

The current baseline is `develop` at the Wave 38 merge. Wave 4 stays in the matrix as a historical snapshot. `dotnet-final` stays the old-product reference. Implementation, verification and release stay separate: a screen can exist while a device check or a published build is still missing.

## Start here

| I want to | Open |
| --- | --- |
| See every feature and its state | [Feature matrix](matrix.md) |
| Pick up work | [Work packages](work-packages.md) |
| Answer an open question | [Decisions](decisions.md) |
| See the evidence for one feature | [Capability details](capabilities.md) |
| See totals, regressions and gaps with no issue | [Coverage](coverage.md) |
| Check a feature and record it | [Verification guide](verification.md) |

By platform: [web](platforms/web.md), [Android](platforms/android.md), [iOS](platforms/ios.md), [Mac Catalyst](platforms/mac-catalyst.md), [Windows](platforms/windows.md), [Linux](platforms/linux.md), [server](platforms/server.md), [shared client](platforms/shared-client.md), [Companion](platforms/companion.md), [connectors](platforms/connector.md), [checks and guides](platforms/checks-and-guides.md).

## Words

Three questions stay separate: does the code do it, has someone tried it, and can a person get it?

| State | Meaning |
| --- | --- |
| Implemented | The code does the whole job. This says nothing about testing or release. |
| Partial | The code does some of the job. The gap says which part is missing. |
| Preserved | Saving keeps the stored value, but a person cannot see or change it fully. |
| Missing | A person cannot do the job. The server may still support it. |
| Retired | A recorded decision ended it. |
| Not applicable | The job does not belong on this platform or version. |
| Unknown | Nobody has recorded enough to say. |

| Tested | Meaning |
| --- | --- |
| Offline tests | Automated tests with fixtures |
| Sample in an app | A rendered app with labeled sample data, or a simulator or emulator |
| Running server | A real DroverHand server with disposable data. The evidence names which server |
| Physical device | A person used it on real hardware |
| Real service | A real provider or push service took part |

The matrix shows the highest level on record for any part of a feature. The details say what that check covered. "Server only" means a missing feature has a tested server side. A check on one host does not prove another.

The Released column covers the React clients, Python server and Kotlin Companion. Published builds of the old product do not count.

| Released | Meaning |
| --- | --- |
| No | Nobody can install it |
| From source | A person can build and run it from `develop` |
| Preview or production | A published build contains it |

## Take a work package

1. Open [work packages](work-packages.md) and choose one whose dependencies are met.
2. Find its tracking issue. If it has none, open one and name the capability IDs it covers. Older related issues often describe the retired client.
3. Assign yourself on the issue. This register never lists owners.
4. Settle any decision the package lists.
5. Follow the [verification guide](verification.md) and update the register in the same pull request.

Issue text can reuse this outline:

```text
Work package: chat-cards
Capabilities: chat.secret-input, chat.agent-cards
Outcome: what a person can do when this closes
Evidence needed: copy the checks from the work package
```

## Update the register

Edit [inventory.json](inventory.json), then run:

```sh
python3 -B docs/migration/register.py write
python3 -B docs/migration/register.py check
python3 -B docs/migration/test_register.py
```

- Never rename or reuse an ID. To split a capability, keep the old ID for one part.
- Keep the gap text to what is missing and why it matters.
- Use `tracks` for an open issue that covers this work in the new product. Use `related` for anything else.
- `retired` needs a settled decision with its record. Deleted code alone is not a decision.
- Bot editor states come from the [React audit](../../client/bot-editor-react-audit.md). Every develop bot row is checked against that working-tree audit, including rows that record an explicit state. Change the audit first. `retired` may stand where the audit still says `preserved`.
- `check` fails on a new v1 operation, client action, bot setting or screen that nobody mapped. It also fails when a develop bot row disagrees with the current audit. That comparison needs no Git history.

Before a new audit, run `python3 -B docs/migration/register.py drift origin/develop` to list capabilities whose files changed. Then update the commits in `refs`, the audit date and the states, and run `check --history`. That check needs full Git history and the `dotnet-final` tag. Wave 4 bot states follow the audit at the Wave 4 commit and stay historical. Current `develop` states follow the working-tree bot editor audit, after that audit is reconciled with the code.

`python3 -B docs/migration/register.py issues` compares cited issues with GitHub. Add `--write` to refresh the saved titles and states. It only reads GitHub.

The OpenAPI contract job runs the offline register check and its tests on pull requests and pushes to `develop` and `main`. Run the history and GitHub issue checks separately when refreshing the audit.

## What this register reuses

| Subject | Source |
| --- | --- |
| Bot settings and their React state | [Inventory](../../client/bot-editor-inventory.json) and [audit](../../client/bot-editor-react-audit.md) |
| Client actions | [actions.ts](../../client/src/actions.ts) and the [gateway inventory](../../client/gateway-inventory.md) |
| Server operations | [v1 contract](../../contracts/openapi/v1.json) |
| Open license reviews | [Android](../../client/android/notices/pending-reviews.json) and [Apple](../../client/apple/notices/pending-reviews.json) |
| .NET to Python projects and remaining server checks | [Project list](../python-backend/projects.csv) and [handoff](../python-backend/HANDOFF.md) |
| Old source | [`dotnet-final`](https://github.com/Forrest-Technologies/droverhand/tree/dotnet-final) |
