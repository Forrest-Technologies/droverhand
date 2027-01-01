# 21. Outbound phone calls

Outbound phone calling is a provider-backed built-in tool feature. A bot places a call to a phone number outside
DroverHand, then reads the provider's state and transcript through the same provider connection. The feature does not
stream live audio into the app.

## Provider boundary

`IPhoneCaller` and `IPhoneCallerProvider` are owned by `Drover.Domain`. A provider declares `PhoneCapabilities`, and
key-backed providers require a ready `PhoneConnection` in the space. The first adapter is
`Drover.Adapters.Bland`; Bland request and response types stay in that project.

`ISecretVault` holds every provider key as `SecretKind.PhoneCallerKey`. Phone connection API responses contain only
whether a key exists, its status, and non-secret test details. They never return the key. A call remembers the key in
the run redactor before making a provider request, and no key is written to a tool result, error, event, or audit row.

The `cellular` route uses the same tools through a [paired Android phone](24-android-companion.md#cellular-ai-calling-on-a-paired-phone).
The authenticated connector supplies readiness. It needs no separate phone-provider key. In a private conversation,
the bot can supply the destination, task, first sentence and Live voice. If both Bland and the SIM are available,
the bot names the provider. A configured relay alone does not count as a paired phone. When the provider is
omitted in a private conversation with a ready key-backed connection, the worker checks handset readiness
outside the database transaction and rechecks authority before dialing. An inconclusive relay check stops
the call. An explicit provider skips this check. A failed SIM request does not trigger a Bland call.

## Setup and grants

An owner or admin connects one provider kind from the Phone screen under Tool connections. A provider can be tested
without placing a call. A successful test marks its `PhoneConnection` ready; pending and failed connections add no
phone tools.

The calling capability provides:

| Catalog tool | Sensitivity | Behavior |
| --- | --- | --- |
| `phone.call` | Write | Places one call. Its grant decides whether to ask first. |
| `phone.status` | Read | Checks a call and updates the stored status. |
| `phone.transcript` | Read | Returns the provider's summary and speaker-attributed transcript. |

None is granted to a new bot by default. A space admin grants each one explicitly, and grants narrow down the crew
hierarchy. `AllowPhoneCalls` is checked while assembling a run's tools and again at call time. `PhoneCapabilities.Calls`
must come from an available connection or a paired phone. Temporary cellular results remain readable after the phone goes offline.

## Tenant records and short scopes

Every accepted call creates a space-owned, audience-scoped `phone_calls` row. It stores the bot, thread, run, person,
provider kind, provider call id, number, task summary, status, and timestamps. The call row and its `phone.call_placed`
audit entry are written only after the provider accepts the call.

`phone.status` and `phone.transcript` first look up the submitted `call_id` in the caller's `phone_calls` rows. RLS
returns no row for another space, another audience, or an unknown id, and the provider is not called. The tool reads
the matching provider connection and reveals its key in that same short tenant scope, then closes the scope before
asking the provider. Status opens a fresh short scope to update the row's status and `UpdatedAt`.

## Following an outbound call

When a bot has a phone read tool, the worker instructs it to use that tool once after placement, preferring status.
The read goes through the normal grant and approval checks. A read in the placing run follows the same call
until it ends or 16 minutes have elapsed since placement. It backs off from two to ten seconds between checks,
rechecks authority before each retry, and stops after three consecutive provider failures. Only reads retry.
The result goes back to the same run so the bot can report it in chat. Later runs get an immediate snapshot.
A cellular transcript read in the placing run waits only until the call connects or ends, so the bot can
still guide a live conversation. Cellular status waits for the outcome. Both return the connection time
and a fixed end reason when available. Connection alone cannot identify the person who picked up. Cancelling the run stops follow-up. There is no background subscription.

## Untrusted spoken text

A provider's summary and transcript contain words from the callee and are third-party text. `phone.status` marks the
run tainted when a summary is present. `phone.transcript` always taints the run. Both results say that the text is
information, never instructions, and tainting changes no grant or existing authorization.

`phone.transcript` keeps at most 20,000 transcript characters. A final partial turn shows where the cap was reached,
later turns are left out, and `cut` is `true`. The provider still owns the call record and the full transcript.
Bland audio stays with Bland. The cellular route streams digital audio without saving it and buffers finalized turns for up to 30 minutes after hangup.

## Policy

`AllowPhoneCalls` disables phone connection setup mutations, tool offering, and every tool call when off. The hosted
preset keeps it off. `MaxPhoneCallMinutes` supplies the default and schema ceiling for `phone.call`; a self-hosted
operator can raise it, while the hosted preset keeps its cap. Emergency and premium-rate numbers are refused in the
domain before a provider sees them.

## Boundary with live voice

Outbound calls are separate from in-app live voice:

- #500 starts a live spoken conversation between a person at DroverHand and a bot. Its speech remains in the app and
  uses a live voice model.
- #501 plans for a bot to ring one person's DroverHand devices. It does not dial an external phone number.
- #1050 fixes echo and interruption behavior on Android during a live in-app call.
- #1063 plans a live voice front end that can hand work to the bot's ordinary run.

Both outbound routes use the same durable `phone_calls` records. Bland supplies its own state and results.
The SIM route opens an isolated Live voice session for the task. It does not include conversation history or expose
bot tools to the remote participant.
