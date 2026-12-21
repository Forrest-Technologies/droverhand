# Verification guide

Use this guide to raise a test level or close a gap. A capability moves only when someone can open the evidence.

## Record evidence

Add an entry to `evidence` in [inventory.json](inventory.json) with four fields:

- `level`: the highest level the check reached
- `shows`: what ran, on which host and server, and what it did not cover
- `source`: a file in this repository, a pull request or a CI run
- `date`: the day it ran

Then add its key to each capability it covers and raise `tested`. The check rejects a level above offline tests without evidence at that level.

For one platform, set `tested` and `note` under `hosts` for that platform. Do not raise the shared level from a check that covers one host's own code.

Never put a token, address of a private server, account name or conversation text in evidence.

## What each level needs

| Level | Needed |
| --- | --- |
| Offline tests | A named test file that passes in CI |
| Sample in an app | The primary action and its failure state, by pointer or touch and by keyboard, at 360 px and desktop width, in light and dark |
| Running server | A disposable Python server built from the commit under test. Checks against the .NET server do not count for new evidence |
| Physical device | Device model, system version, build identity, and quitting and reopening the app |
| Real service | The provider and the date. Keep the cost small and use an account meant for testing |

## Check by platform

| Platform | Also check |
| --- | --- |
| Web | Chromium, Firefox and Safari. A browser that once ran the old client. Keyboard and screen reader |
| Android | A physical phone, with the old app still installed. Back button, rotation, large text, background and resume |
| iOS | A physical iPhone with a signed build. Session after a restart, interruption by a phone call, background and resume |
| Mac Catalyst | A clean Mac with the notarized download. Session after quitting, keyboard, window sizes, Gatekeeper |
| Windows and Linux | The browser client, until a decision says otherwise |
| Companion | A physical phone with Android 11 or newer. Pairing, stop control, refusal of protected apps, update over the old app |
| Server | An empty database and a copy of a real .NET database. Backup and rollback. A second space that must see nothing |

## Close a gap

1. Every check listed for the [work package](work-packages.md) has evidence.
2. The permission case is covered: a member without the right cannot see or use the control, and the server refuses the request.
3. The loading, empty, long and failure states are readable.
4. The states, gap text and evidence in the inventory match the code.
5. `check` passes, and the issue links to the evidence.

Removing the gap does not close the issue. An issue closes when its own acceptance criteria have evidence.

## Before a release

- Read the [decisions](decisions.md) that are still open.
- Name in the release notes every gap that a person moving from the old app will meet. [Coverage](coverage.md#in-the-old-product-and-missing-now) lists them.
- Set `released` on the platform to Preview only after a published build exists. Record whether anyone installed it. A later `develop` commit is not in that build until a newer preview ships.
