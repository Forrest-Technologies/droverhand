# Phone providers

Issue: #1227 (phone provider setup under Tool connections).

Wording follows the [copy guide](copy-guide.md).

## Where it lives

A phone provider is an app that gives bots tools. It sits in the **Apps** section on Tool connections (`/tools`) as a `ListCard` titled `Phone`, opening its own setup screen at `/tools/phone`. It is not on the Voice page.

## Screen job

Connect phone providers to the space, test and replace their encrypted keys, and see the phone tools each ready provider adds.

## States

| State | What shows |
| --- | --- |
| Loading | `Loading phone connections.` |
| Failed | `DroverHand could not load the phone connections`, the cause, `Try again` |
| Phone calls off on the server | `Phone calls are turned off on this server.` |
| Nothing connected (owner or admin) | `No phone provider yet`, `Connect a phone provider so bots can place and check calls. Keys are stored encrypted and never shown again.`, `Connect a phone provider` |
| Nothing connected (member) | `This space has no phone provider yet. A space owner or admin can connect one.` |
| Connected | One `ListCard` per connected provider showing its name, `Key stored`, last tested time, status badge (`Connected`, `Needs a test`, `Test failed`), and a `More` icon menu for owners and admins (`Test connection`, `Replace key`, `Disconnect {provider}`). Ready connections list the tools added to the space in plain words (`Place a phone call`, `Check a phone call`, `Read a call transcript`). |

Each space may connect more than one phone provider, at most one per provider kind. The `+` button in the header opens **Connect a phone provider** whenever at least one offered kind is not yet connected.

## Connect sheet, replace key, disconnect

- **Connect a phone provider**: provider picker (`Provider`) showing unconnected kinds, key hint from the server, `API key` password field (`Stored encrypted and never shown again.`), the plain-language list of tools the chosen provider adds, `Cancel`, and `Connect` (saves and runs a read-only test).
- **Replace the key for {provider}**: `New key` password field (`Stored encrypted and never shown again.`), `Cancel`, and `Save key`. Replacing a key resets the connection to `Needs a test`.
- **Disconnect {provider}?**: explains that the stored key is deleted and phone tools are removed from bots, with `Keep connection` and `Disconnect`.
