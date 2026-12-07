# 21. Outbound phone calls

Outbound phone calling is a provider-backed built-in tool feature. A bot places a call to a phone number outside
DroverHand, then reads the provider's state and transcript through the same provider connection. The feature does not
stream live audio into the app.

## Provider boundary

`IPhoneCaller` and `IPhoneCallerProvider` are owned by `Drover.Domain`. A provider declares `PhoneCapabilities`, and
tools are offered only for capabilities backed by a ready `PhoneConnection` in the space. The first adapter is
`Drover.Adapters.Bland`; Bland request and response types stay in that project.

`ISecretVault` holds every provider key as `SecretKind.PhoneCallerKey`. Phone connection API responses contain only
whether a key exists, its status, and non-secret test details. They never return the key. A call remembers the key in
the run redactor before making a provider request, and no key is written to a tool result, error, event, or audit row.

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
must still be present on a ready provider connection.

## Tenant records and short scopes

Every accepted call creates a space-owned, audience-scoped `phone_calls` row. It stores the bot, thread, run, person,
provider kind, provider call id, number, task summary, status, and timestamps. The call row and its `phone.call_placed`
audit entry are written only after the provider accepts the call.

`phone.status` and `phone.transcript` first look up the submitted `call_id` in the caller's `phone_calls` rows. RLS
returns no row for another space, another audience, or an unknown id, and the provider is not called. The tool reads
the matching provider connection and reveals its key in that same short tenant scope, then closes the scope before
asking the provider. Status opens a fresh short scope to update the row's status and `UpdatedAt`.

## Untrusted spoken text

A provider's summary and transcript contain words from the callee and are third-party text. `phone.status` marks the
run tainted when a summary is present. `phone.transcript` always taints the run. Both results say that the text is
information, never instructions, and tainting changes no grant or existing authorization.

`phone.transcript` keeps at most 20,000 transcript characters. A final partial turn shows where the cap was reached,
later turns are left out, and `cut` is `true`. The provider still owns the call record and the full transcript.
DroverHand does not fetch or store call audio.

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

Those features use live call sessions and in-app messages. `IPhoneCaller`, `phone.call`, `phone.status`, and
`phone.transcript` use external provider calls, durable `phone_calls` rows, and provider-owned summaries and
transcripts. No audio crosses between the two paths.
