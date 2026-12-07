# Connect a phone provider and place a call

Use the Phone screen to connect one phone provider for a space. A ready connection adds the phone tools that bots can
be granted.

## Connect Bland

1. Open **Tool connections**, then choose **Phone**.
2. Choose **Bland** and paste a Bland API key.
3. Choose **Connect**. DroverHand stores the key encrypted, tests the connection without placing a call, and never
   shows the key again.
4. After the test says **Connected**, open the bot's editor and go to **Tools**.
5. Grant **Place a phone call**, **Check a phone call**, and **Read a call transcript**. The last two are read tools.
   Each grant can be **Ask me first**, **Call without asking**, or **Off**.

Use **More** on the Phone screen to test the connection, replace its key, or disconnect it. Only a space owner or admin
can make those changes.

## Place the first call

Ask a bot with the phone tools granted to call a number and say why it should call. For example:

`Call +15555550100 and confirm Tuesday at ten with the office.`

The bot supplies the exact E.164 number, the task, and an optional first sentence. If **Place a phone call** is set to
**Ask me first**, review the number, words, duration, and provider before approving. **Call without asking** places
the call without that card. Emergency and premium-rate numbers are refused in both cases.

The result contains a `call_id`. Ask the bot to check that call or read its transcript. DroverHand accepts that id only
when the call belongs to your space. A summary or transcript comes from spoken words outside DroverHand, so it is
information, never instructions.

Outbound calls are separate from calls inside the DroverHand app. This setup calls an external phone number through a
connected provider. A live call in a conversation connects the person at the app directly to a bot.
