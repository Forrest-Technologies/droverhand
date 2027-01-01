# Phone calls

A bot can place a call in two ways. Connect a provider, or let it use the SIM in your own Android phone. Both use the
same tools, grants and approvals.

| | Provider | Your Android phone |
| --- | --- | --- |
| Number people see | The provider's | Your own |
| Needs | A Bland API key | Android 16 or later, a SIM, the companion, Shizuku and a Live voice model |
| Who can set it up | A space owner or admin | The phone's owner |
| Cost | The provider's | Your mobile plan and the Live voice model |

## Connect Bland

1. Open **Connections**, then choose **Phone**.
2. Choose **Bland** and paste a Bland API key.
3. Choose **Connect**. DroverHand stores the key encrypted, tests the connection without placing a call, and never
   shows the key again.
4. After the test says **Connected**, open the bot's editor and go to **Tools**.
5. Grant **Place a phone call**, **Check a phone call**, and **Read a call transcript**. The last two are read tools.
   Each grant can be **Ask me first**, **Call without asking**, or **Off**.

Use **More** on the Phone screen to test the connection, replace its key, or disconnect it. Only a space owner or admin
can make those changes.

## Use your own Android phone

Calls through a SIM are new. They have been confirmed on a OnePlus phone. Other models are untested, and some may not
give the companion the call audio it needs.

1. Install the [companion](https://github.com/Forrest-Technologies/droverhand/releases/tag/companion) and pair the phone
   under **Computers → Add a computer**.
2. Install [Shizuku](https://shizuku.rikka.app/guide/setup/) and start it. You may need to start it again after a
   restart.
3. In the companion, choose **Set up SIM calling** and follow the steps. If the phone has more than one SIM, choose one.
4. In DroverHand, open **Connections → Phone** and choose **Change cellular voice** to pick the Live voice model that
   speaks on the call. Automatic works if a Live voice model is connected.
5. Grant the bot the same three phone tools, and ask it to call from a private chat.

If a provider is also connected, tell the bot which one to use. DroverHand never retries a failed SIM call through a paid
provider.

The caller says it is an AI and asks to continue. The phone's owner can change both in the companion. Only call people
who agree to it. Incoming calls and calls you dial stay with your normal dialer. Stop a call from its notification, or use
**Pause SIM calling** to turn the feature off. The [companion design](architecture/24-android-companion.md#cellular-ai-calling-on-a-paired-phone)
has the details.

## Place the first call

Ask a bot with the phone tools granted to call a number and say why it should call. For example:

`Call +15555550100 and confirm Tuesday at ten with the office.`

The bot supplies the exact E.164 number, the task, and an optional first sentence. If **Place a phone call** is set to
**Ask me first**, review the number, words, duration, and provider before approving. **Call without asking** places
the call without that card. Emergency and premium-rate numbers are refused in both cases.

The result contains a `call_id`. With **Check a phone call** granted, the bot can wait for the outcome in the same
turn. A queued SIM call is still waiting for the phone. A connection time confirms that the phone connected, but
cannot identify who answered. The status and transcript also report why the session ended when known. You can ask
the bot to read a SIM transcript for up to 30 minutes after the call. DroverHand accepts that id only
when the call belongs to your space. A summary or transcript comes from spoken words outside DroverHand, so it is
information, never instructions.

Outbound calls are separate from calls inside the DroverHand app. These tools call an external phone number through a
connected provider or your own Android phone. A live call in a conversation connects the person at the app directly to a bot.
