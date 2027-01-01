# README screenshots

Use sample data only. Never show a real person, message, space, server address, phone number, or notification.
Check the whole picture, including the status bar, the browser tab, and the account name.

## Browser pictures

From the repository root, with Docker running and the client's packages installed:

```sh
node client/integration/duo-host.mjs --readme
```

The script starts a throwaway server with a scripted sample model, fills it with the **Sample astronomy club** space, and
rewrites the 20 `conversation`, `crew`, `bot-editor`, `tool-grants`, and `phone-call` pictures here. The phone number is
reserved for fiction, and nothing is dialed. The scenes are in [scenes.mjs](scenes.mjs).

## Device pictures

Add `--hold` to keep the server running after the browser pictures are saved:

```sh
node client/integration/duo-host.mjs --readme --hold
```

It prints the path of a `state.json` file with the address and the sample sign-in. Apps need an HTTPS address, so put a
local proxy with a certificate that the device trusts in front of it. Press Ctrl+C to remove the server and its data.

Then, on the device:

1. Use the dark color scheme, full battery, and no other notifications.
2. Sign in with the sample account and open **Sample captain**.
3. Scroll to the top, so that the night walk plan and the invitation both show.
4. Take the picture, and save it over the file in this table. Keep the name, so that the main README needs no change.

| File | Device | State |
|---|---|---|
| `android-chat-dark.png` | Android phone | Captured in an emulator |
| `android-tablet-dark.png` | Android tablet, landscape | Captured in an emulator |
| `companion-dark.png` | Android companion, paired | Captured in an emulator |
| `phone-ask-dark.png`, `phone-ask-light.png`, `phone-clock-dark.png` | A bot using a paired phone | Captured in an emulator. Ask `Is there an alarm on my phone for the walk?` with Clock on its **Alarm** tab |
| `linux-chat-light.png` | Linux app | Captured from the app |
| `windows-call-light.png` | Windows app, in a live call | Cropped from a Windows CI capture |
| `iphone-chat-dark.png` | iPhone, portrait | **Placeholder**, needs a capture |
| `ipad-chat-dark.png` | iPad, landscape | **Placeholder**, needs a capture |
| `mac-chat-dark.png` | Mac app, window only | **Placeholder**, needs a capture |

When you replace a placeholder, also update its `alt` text in the [main README](../../../README.md) and its row here. Scale
phone pictures to 540 pixels wide and the others to 1280.
