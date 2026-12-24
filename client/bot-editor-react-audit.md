# Bot editor React reachability audit

Reviewed 2026-12-18 for #1845 at `eaab3cf6`, based on `343b2c19`. The Rules and Routines follow-up uses baseline `756f6787` and a separate offline browser check. Thread model overrides and project bot scope were subsequently checked against the merged registrations and offline tests only. The #1841 [inventory](bot-editor-inventory.json) still uses baseline `2d9283c7`. See the [prior matrix](bot-editor-parity.md) and [coverage check](tests/bot-editor-react-audit.test.mjs).

Reconciled 2026-12-20 against Wave 38 develop `e499b2c`. That pass reads the merged Settings screens, waiting-run controls and registered actions. It does not credit later waves. Space rules and bot defaults have screens. Waiting runs can take over a sandbox snapshot, send input and answer a secret card. Wave 38 lacked a standalone sandbox console.

Three settings were added after that pass, with the memory work of #2009: `memory.service`, `memory.search_limits` and `memory.skill_review`. The totals below include them. They were checked in Chromium against sample data, not on a device.

**Original verification used the labeled offline Crew sample in Chromium and on the iPhone Duo simulator.** Section 5 lists the exercised flows. Live-host reachability means the screen calls actions registered on `createApiTransport`. These checks used no live account, server or external provider. The Apple and Android live entries use that transport. The rollback `index.js` entry still uses `pilotRequest`.

### Wave 41 branch verification

The totals and machine-readable rows below retain the merged Wave 38 baseline. The [Crew sandbox sample](browser/sandboxManagement.mjs) exercises four later changes on the integration branch.

| Inventory row | Branch behavior |
| --- | --- |
| `sandbox.size_cpu_memory` | Owners and admins choose provider-supported sizes for the next creation. |
| `sandbox.status_and_git_links` | Crew shows the current status on refresh and the Git access available to the caller. |
| `secondary.bot_sandbox_console` | Confirm lifecycle changes, run individual commands and control a screen snapshot. Input is non-exclusive. |
| `secondary.sandbox_secrets` | Manage write-only values, scope, bindings and history. Members see permitted metadata. |

These checks use offline Chromium samples. Native devices and live providers remain unverified.

### Waves 55–57 branch verification

The totals and machine-readable rows below retain the merged Wave 38 baseline. This pass reads the Waves 55–57 screens on this branch. It does not change the Wave 38 statuses, and it does not claim a published build.

| Inventory row | Branch behavior |
| --- | --- |
| `secondary.bot_sandbox_console` | Wave 57 adds an interactive terminal and a live screen with confirmed takeover and handback. Unsupported providers keep the command form and snapshot path. The signed-in client registers `sandboxTerminal` and `sandboxLiveScreen`. The [sandbox live sample](browser/sandboxLive.mjs) used simulated streams. |

Look rows for live avatar identity are unchanged. Wave 55 adds call renderers, which sit outside this editor audit. Appearance is not a bot-editor inventory row.

These checks use offline tests and Chromium samples. Real sandbox providers, live avatar providers, physical devices and end-to-end streaming remain unverified. A loopback WebSocket test checks PNG delivery and control. A second loopback test checks terminal input and resizing.

### Wave 58 branch verification

The [routine delivery sample](browser/routineDeliveries.mjs) exercises the controls for `routines.call_advanced_api_only` on this branch. Editors can page through delivery history, inspect runs, stop calls and adjust limits. Only the creator can resume calls. The space limit can be set or reset, but the API does not return the stored override. The machine-readable rows below retain the Wave 38 baseline. The sample uses simulated deliveries.

## 1. Totals

| Status | Count | Meaning |
| --- | ---: | --- |
| `editable` | 69 | A current React screen can change it, and every action that screen needs is registered on `createApiTransport`. |
| `partial` | 1 | A current React screen does part of the job. The rest is still absent. |
| `preserved` | 3 | The TypeScript definition save keeps the stored value. No current screen edits it. Some rows still show a read-only summary. |
| `pilot_only` | 0 | A current React screen uses it, but at least one required action is missing from `implementedActions`, so Apple/Android live hosts fail closed. |
| `missing` | 4 | The full job is absent. A partial screen can expose a subset, such as reading a stored value. |
| **Total** | **77** | Every inventory ID is classified once. |

The same entries also track the evidence for each layer.

| Reach | Count |
| --- | ---: |
| Server OpenAPI operation still present | 77 |
| Current React screen present (`yes` or `partial`) | 73 |
| All required TypeScript actions registered | 75 |
| Reachable on a live `createApiTransport` host | 69 |

`pilotCoverage.status` in the inventory is the older `2d9283c7` snapshot. It is not reused as the current status.

## 2. How status was decided

1. **Screen.** `App.tsx` mounts Crew, Tools, Preferences, Chat/Options, SideChats/BotRecords, and ProjectView. A control counts only if that tree renders it.
2. **TypeScript actions.** `client/src/actions.ts` `implementedActions` is the live-host allow-list. An action that exists only on `pilotRequest` is not registered.
3. **Server.** Each inventory OpenAPI operation was checked against `contracts/openapi/v1.json` and the matching endpoint maps. All 77 entries have their listed operations.
4. **Preservation.** `updateRequest` in `client/src/botDefinition.ts` sends `null` for an unchanged nested object, and `BotViews.ToEdit` keeps the stored object when the request field is `null`. When a nested object does change, merge helpers copy unedited siblings (`fallbacks`, note limits, sandbox size, `maxJudgedChecks`, retired `sheetFileId`).

Native `BotDraft.ToRequest()` still builds `ModelSettingsBody` without `Fallbacks` or `UseSpaceFallbacks`. `BotViews.Read` still turns a null fallback list into `[]`. That native wipe is unchanged. The shared TypeScript save does not repeat it.

## 3. Entry register

| ID | Status | Screen | TS actions | Live host | Evidence |
| --- | --- | --- | --- | --- | --- |
| `bot.name` | editable | yes | yes | yes | Crew Profile name field; `definition` / `updateBot` / `makeBot`. |
| `bot.handle` | editable | yes | yes | yes | Crew handle editor and revert. Save can set `handleFollowsName`. The handle field does not preview the new stem while the name is typed. |
| `bot.description_for_bots` | editable | yes | yes | yes | Crew Profile purpose field. |
| `bot.instructions` | editable | yes | yes | yes | Crew Instructions. Create still requires non-empty instructions (`Crew.tsx` valid check); the server allows empty. |
| `bot.ignores_space_instructions` | editable | partial | yes | yes | Toggle is on Instructions. Crew does not call `instructions`, so active space blocks are not previewed inline. |
| `bot.readonly_metadata` | preserved | partial | yes | no | `definition` returns id, depth, makers. Crew shows tree depth, reports, status, and handle. Maker ids are not shown. |
| `bot.lifecycle.create` | editable | yes | yes | yes | Crew New bot → `newBot` + `makeBot`. TypeScript create posts, reloads definition, and can PUT extra definition. No Bot Defaults prefill. |
| `bot.lifecycle.status` | editable | yes | yes | yes | Team Pause/Resume; blocked while dirty. `pauseBot` / `resumeBot`. |
| `bot.lifecycle.parent` | editable | yes | yes | yes | Crew Move and Reports to. `moveBot`. Does not reload tools after the move. |
| `bot.lifecycle.duplicate` | editable | yes | yes | yes | Team Duplicate. `duplicateBot`. |
| `bot.lifecycle.remove` | editable | yes | yes | yes | Team requires a clean draft, an explicit decision about reports and a separate confirmation. The handler checks the reviewed crew again. |
| `bot.lifecycle.export` | editable | yes | yes | yes | Export from Team and availability. |
| `model.connection_and_model` | editable | partial | yes | yes | Crew can copy the current space default and shows when both connection and model match. Future changes do not follow automatically. No favorites or space-wide picker. |
| `model.temperature` | editable | yes | yes | yes | Response limits; decimal comma and `0` accepted in `crewTree.modelLimits`. |
| `model.max_output_tokens` | editable | yes | yes | yes | Response limits checks the catalog ceiling as well as the global range and offers a clear-to-default field. |
| `model.reasoning_effort` | editable | yes | yes | yes | ModelEditor lists the selected model’s effort levels and lets the model decide when cleared. |
| `model.web_search` | editable | yes | yes | yes | ModelEditor offers Off, When needed and Always on supporting models. |
| `model.structured_output` | editable | yes | yes | yes | ModelEditor exposes this switch only when supported. Switching models discloses resets. |
| `model.screen_reader` | editable | yes | yes | yes | The desktop and space policy gate a vision reader across connections. Returning to the bot model clears the override. |
| `model.fallbacks_and_chain` | editable | yes | yes | yes | Crew reads the effective chain and space list with `botFallbacks`. Save writes the bot’s ordered list and inheritance with `updateBot` or `saveSandbox`. |
| `look.picture_upload` | editable | partial | yes | yes | Requires a host file picker and binary transfer. Apple and Android supply these ports. Android device verification remains pending. The server crops the image. |
| `look.picture_generate` | editable | yes | yes | yes | Choose a generated picture and save the staged portrait. |
| `look.avatar_emoji` | editable | yes | yes | yes | Look symbol presets and custom input. Hidden when `sheetFileId` or `liveFace` is set. |
| `look.retired_sprite_animation` | preserved | partial | yes | no | Look editor stays closed when `sheetFileId` is set. Save copies the stored sheet. Create/start/accept remain `410 Gone`. |
| `look.live_avatar_simli` | editable | yes | yes | yes | Live avatar lists connected faces and accepts an ID. Voice only clears the live identity. The still look remains visible. |
| `look.live_avatar_talking_avatar` | editable | yes | yes | yes | A connected service exposes the avatar ID. Changing providers clears the other ID and checks for concurrent edits. |
| `voice.speak` | editable | partial | yes | yes | Read aloud has its own speech model, listed voices, custom ID where supported and reset. No audio sample. |
| `voice.live` | editable | partial | yes | yes | Live calls has independent voice choices and reset. The fixture checks that the read-aloud override survives. No live sample. |
| `tools.approval_level` | editable | partial | yes | yes | Approvals section filters by server floor and space lock. Ancestor ceiling is still absent from `GET /definition`. |
| `tools.single_grant` | editable | partial | yes | yes | Tools disables choices above the parent ceiling and Allow on always-ask tools. |
| `tools.bulk_group_grants` | editable | yes | yes | yes | Review Off, Read only, Ask or Allow for one group. Changes use a single scoped PUT and preserve parent limits. |
| `tools.definition_review_confirm` | editable | partial | yes | yes | Tool permissions compares the accepted and current schemas. A second action confirms the exact hash for all bots. The grant stays unchanged. |
| `rules.bot_rules_crud` | editable | yes | yes | yes | Create from a starter or build a check. Edit, turn on or off and remove local rules with confirmation. Inherited rows identify their source. Extension starters and undo are absent. |
| `rules.sentence_and_trial` | editable | yes | yes | yes | The server’s offer controls sentence drafting. Try saved rules or a draft with the edited rule ID. Samples stay in the open form. |
| `rules.space_rule_bot_toggle` | editable | yes | yes | yes | Rules shows locked and inherited checks. A confirmed opt-out or opt-in for an enabled, unlocked space rule checks the latest version. |
| `rules.suggest_rules` | editable | yes | yes | yes | Memory and initiative switch. Native still hides this toggle. |
| `memory.enabled` | editable | yes | yes | yes | Personal memory shows a matching default or a space lock when available. |
| `memory.initiative_allowed` | editable | yes | yes | yes | Allow initiative switch. |
| `memory.compaction` | editable | yes | yes | yes | Compaction offers a summary or a sliding window. |
| `memory.compaction_threshold` | editable | yes | yes | yes | Default, percent or token count with a model estimate when context size is known. |
| `memory.keep_recent_messages` | editable | yes | yes | yes | Compaction can keep zero recent messages or return to the default. |
| `memory.note_character_limits` | editable | yes | yes | yes | Memory and initiative shows per-note and per-person character counts when personal memory is on. |
| `memory.service` | editable | yes | yes | yes | Memory and initiative has a switch for the memory service and says when it does not answer. Added after the audit. |
| `memory.search_limits` | editable | yes | yes | yes | Memory and initiative sets the most results and characters of a search by meaning. Added after the audit. |
| `memory.skill_review` | editable | yes | yes | yes | Memory and initiative sets the quiet minutes and messages before a skill review. Added after the audit. |
| `routines.crud_and_run_once` | editable | partial | yes | yes | Create time schedules off, check cron and zone, edit owned prompts and schedules, confirm run once and removal. Existing incoming routines retain their trigger and setup. |
| `routines.call_secret_and_options` | editable | yes | yes | yes | Create off, copy or discard the one-time secret and confirm creator-only replacement. |
| `routines.call_advanced_api_only` | missing | no | no | no | Server call-auth/filter/delivery routes remain. |
| `sandbox.policy_and_sharing` | editable | yes | yes | yes | Sandbox shows the space default or limit. Sharing by name excludes the current bot and supports multiple choices. |
| `sandbox.network_and_hosts` | editable | yes | yes | yes | Provider and space limits narrow the choices. Named hosts are validated and deduplicated. A retired network stays visible for downgrade. |
| `sandbox.idle_timeout_minutes` | editable | yes | yes | yes | Blank uses the server default. The draft checks whole minutes against the server maximum. |
| `sandbox.desktop` | editable | yes | yes | yes | The desktop switch warns about file loss. Turning it off clears pending screen grants. |
| `sandbox.staged_tool_grants` | editable | yes | yes | yes | Sandbox stages individual sandbox and desktop tools within the ceiling. The definition saves first. Recovery retries remaining grants only. |
| `sandbox.size_cpu_memory` | preserved | no | yes | no | Merge keeps `size`, `cpu`, `memoryMb`. |
| `sandbox.status_and_git_links` | missing | partial | yes | no | Sandbox reads status and a Git access summary with the sandbox options. No continuously updated status or links. |
| `team.build_limits` | editable | yes | yes | yes | Team and availability sets direct reports and depth below the bot. |
| `limits.run_limits` | editable | yes | yes | yes | Set calls, tokens and handoffs within the lower of the known space and locked limits. |
| `limits.max_judged_checks` | editable | yes | yes | yes | Run limits accepts zero or an empty field. The server checks its own ceiling. |
| `limits.accepts_bot_requests` | editable | yes | yes | yes | Memory and initiative switch. |
| `secondary.bot_list_import` | editable | yes | yes | yes | Review the file and hidden characters before confirming a paused import. |
| `secondary.meet_bot_onboarding` | editable | yes | yes | yes | Wave 5 FirstBot uses a ready connection and opens the new bot’s main chat. Tested with offline Chromium fixtures. |
| `secondary.space_bot_defaults` | editable | yes | yes | yes | Settings → Bot defaults. Members can read. Admins preview impact, save and apply to existing bots. |
| `secondary.space_approvals` | editable | yes | yes | yes | Settings Approvals. `approvals` and `setApprovals`. |
| `secondary.space_instructions` | editable | yes | yes | yes | Settings can load and save shared instructions and reply style. |
| `secondary.space_rules` | editable | yes | yes | yes | Settings → Rules for all bots. Admins create, edit, lock and remove space rules. Members do not see the row. |
| `secondary.space_voice_and_avatars` | editable | yes | yes | yes | Settings → Voice lets admins choose models and voices, play samples and manage avatar keys. |
| `secondary.space_routines` | editable | yes | yes | yes | Browse space and personal routines and turn off a personal routine. |
| `secondary.chat_rule_suggestion` | editable | yes | yes | yes | The author can decline, reconsider or add a rule for one bot or all bots. |
| `secondary.chat_bot_notify` | editable | yes | yes | yes | Change personal notifications on the Crew card. |
| `secondary.chat_thread_model_override` | editable | yes | yes | yes | Chat settings Options lists models across connections and can choose or clear a thread override. |
| `secondary.chat_bot_memory_notes` | editable | yes | yes | yes | Memory can load, add, change, forget and restore notes. Show in chat still requires thread. |
| `secondary.bot_initiative_and_plan` | editable | yes | yes | yes | Edit personal initiative, quiet hours, budgets and plan entries, or pause and resume. |
| `secondary.bot_sandbox_console` | partial | partial | yes | no | Waiting runs can take over a snapshot, send input and answer a secret card. There is no standalone console, terminal or lifecycle page. |
| `secondary.sandbox_secrets` | missing | no | no | no | Server sandbox-secret routes remain. No UI in Native or React. |
| `secondary.git_bot_access` | editable | yes | yes | yes | Choose repository access for bots from a connected Git account. |
| `secondary.connector_bot_access` | missing | no | yes | no | The transport can replace the allowed bots. No computer access screen. |
| `secondary.project_bot_scope` | editable | yes | yes | yes | ProjectView assigns bots through `getProject` / `editProject` / `projects`. Empty `botIds` still means any active bot. |

## 4. Remaining jobs

- Delivery history and advanced call setup remain outside the editor. Rule removal requires confirmation and has no undo.
- Definition review starts in Tool permissions. Connections has no comparison view.
- The model default action copies the current choice. Editing the shared space fallback list is a Settings job, not a bot-editor field.
- Voice sample playback, actual calls, live video rendering and still-image generation are separate from choosing an identity. The editor makes no preview calls.
- Sandbox sizing still lacks an editor. Console access is limited to waiting-run takeover and secret cards.

## 5. Evidence from the sample

[The browser interaction check](tests/fixtures/check-editor.mjs) enters Crew through Edit Scout. It covers failed load and save recovery, search, keyboard and touch, focus through resizing, return to profile, discard and a single save across sections. It reopens voice, video face, reasoning effort, web search, structured output and vision reader choices. It also exercises a model ceiling, independent voice reset, locked rules, routine status, space-wide tool review, pending grant recovery and keeping reports when removing a sample bot.

The local Chromium review used 360 and 1280 px in Daybreak light, Daybreak dark and Night Yard dark. The narrow view kept Save and Back above the scrolling controls. The wider view retained the illustrated index. Long model IDs stayed in the input. Missing providers, loading and failed saves used the same layouts.

On iPhone Duo the offline simulator host opened the split editor. A touch round trip saved River for calls, Sky for video and High for reasoning. A second run used search to stage Ask first after choosing Dawn for read aloud. The sample failed the grant after the definition save. Retry returned to Crew and the reopened profile retained Dawn. These runs covered a subset of the register.

### Rules and Routines follow-up

The editor helps a person choose what a bot checks or when it works and review the effect before saving. The original Rules list stopped at status changes. Routines displayed raw cron. [The automation interaction check](tests/fixtures/check-automation.mjs) opens Crew with the labeled observatory sample. It checks inherited restrictions, sentence availability, an unsaved trial and replacement trial, failed writes, draft retention on Back and section changes, empty lists, cron refusal, time-zone fallback, non-owner restrictions, schedule creation off, editing, run-once confirmation and removal. The request fixture simulates the responses. No model evaluated a real sample and no run started.

The follow-up Chromium review used touch and keyboard at 360 and 1280 px in Daybreak and Front Office, dark and light. It included long prompts, empty lists, loading and failed saves. The split index stayed beside the desktop form. On the phone, expanding the prompt keeps the full text available without pushing actions below a long prompt by default. Device evidence above applies only to the earlier review.

### Incoming calls

At `6bd72f063` the editor offered only time schedules for new routines. [The incoming-call check](tests/fixtures/check-incoming.mjs) uses the labeled offline Crew sample and a simulated clipboard. It checks disabled, loading and failed options, draft discard and recovery, creation off, copy failure, Escape, closing after copy, creator-only replacement, signed calls and a missing reveal. [Draft tests](tests/bot-routine-draft.test.mjs) check that list rows omit the secret. One Chromium worker ran keyboard and touch checks at 360 and 1280 px in Daybreak and Night Yard, light and dark. Night Yard used the archived palette. No live calls, real secrets or device checks were involved.

### Group tool access

The original Tool permissions screen at `6bd72f063` edited one tool at a time. [The group interaction check](tests/fixtures/check-bulk.mjs) opens the labeled Crew sample through Edit Pip. It covers search without bulk actions, empty and loading lists, parent and approval limits, confirmation and cancellation, a refused write and reload, missing tools, pending review and separate computer and connection groups. The same single-worker Chromium matrix as Incoming calls used keyboard and touch. [Transport tests](tests/bot-tool-grants.test.mjs) verify scope, changed rows only, stale review refusal, one atomic request and response validation. The server responses were simulated. The shared client keeps individual controls for tools without a group identifier.

### Sandbox follow-up

A person can decide who shares the bot’s sandbox and what it can reach before saving the profile. The Team view previously mixed a read-only policy with grants and lifecycle actions. Sandbox now has a searchable section and shares the draft with Model. [The sandbox interaction check](tests/fixtures/check-sandbox.mjs) covers named sharing, policy changes, invalid hosts and minutes, inherited limits, retired choices, discard, failed saves and retrying pending grants. [Offline action tests](tests/bot-sandbox.test.mjs) check that a reader change or reset survives the same write as network settings and custom sizing.

The follow-up started at `f23187036`. Chromium used the labeled observatory sample with keyboard and touch at 360 and 1280 px in dark and light. Save and retry remained reachable with long host names. The sample also exercised loading, missing providers and failed loads. Earlier simulator results do not cover these controls.

### Memory and limits follow-up

Starting at `8df436c7d`, [the Crew interaction check](tests/fixtures/check-memory-limits.mjs) uses the labeled observatory sample to search, edit, discard, recover from a refused save, retry a pending grant and reopen the saved definition. [Draft tests](tests/bot-limits.test.mjs) check the combined definition request, explicit zeros, clearing, unknown bounds and locked defaults.

Single-worker Chromium at 360 and 1280 px kept Save above the scrolling fields in Daybreak and Front Office, dark and light. The shorter Compaction title fits beside Save. The sample supplies run options on request. Crew requests run options when opening a bot for editing. The definition handler loads the options alongside the definition and checks them again on a run-limit save. The editor shows unavailable bounds separately from an explicit absence of limits. The server's options omit the judged-check maximum. The earlier device checks do not cover this follow-up.

### Fallback models follow-up

A person can see which models follow the primary and choose whether this bot follows the space or keeps its own order. At `dd5147e10` the Model pane already filled a desktop view with the primary model and its settings. A searchable section beside Model now shows the effective order, including warnings and skipped entries. Turning off inheritance copies the space list. The order is labeled as a draft until saved. Reset affects only fallback changes.

[The Crew interaction check](tests/fixtures/check-fallbacks.mjs) uses the labeled observatory sample. It covers keyboard focus after reordering, pointer and touch input, removing and adding choices, the five-model limit, a primary conflict, restoring inheritance, discard, empty lists and recovery after failed reads or writes. The reopened sample retains reasoning effort, temperature and sandbox timeout. [Offline action tests](tests/bot-model-fallbacks.test.mjs) verify a single definition write with other profile edits.

Single-worker Chromium at 360 and 1280 px in Daybreak and Front Office, dark and light, kept Save above the scrolling list. The picker shortened a long model identifier without widening the pane. The earlier device results do not cover fallback editing. The sample did not run a model or change a space setting.

### Wave 31 Crew controls

At `963522a80`, the [Chromium sample](browser/crewManagement.mjs) checks import review and confirmation, export contents, portrait staging before Save, and personal notifications without device registration. It uses touch, keyboard and pointer at 360 and 1280 px in light and dark. The earlier simulator results do not cover these controls.

### Wave 32 space voice controls

At `d6373afec`, the [Chromium speech sample](browser/chatSpeech.mjs) exercises voice edits, sample playback, avatar key replacement and confirmed removal with synthetic responses. It checks that members cannot edit space settings. No live keys or devices were used.

### Wave 34 suggested rules

The [Chromium sample](browser/conversationCards.mjs) at `8763c8f17` checks that the author sees a suggestion only after history confirms it. It exercises decline, reconsideration and scope selection using simulated responses.

### Waves 33 and 35

The [initiative and routines sample](browser/initiativeRoutines.mjs) checks plan and settings edits and routine turn-off. The [connections sample](browser/serviceConnections.mjs) checks Git repository choices. Both use simulated responses in Chromium. Neither proves live scheduling or provider access.

### Wave 38 Settings and waiting-run controls

At Wave 38 develop `e499b2c`, Settings mounts [Bot defaults](src/BotDefaultsSettings.tsx) and, for owners and admins, [Rules for all bots](src/SpaceRules.tsx). The [bot defaults sample](browser/botDefaults.mjs) and [space rules sample](browser/spaceRules.mjs) exercise those screens with simulated responses. Waiting [Runs](src/Runs.tsx) can open a [screen takeover](src/ScreenRequest.tsx) or a [secret card](src/SecretRequest.tsx). The [waiting sample](browser/waiting.mjs) covers those cards. None of these screens is a standalone sandbox console: there is no terminal, and pause, rebuild and turn-off stay off that path. This reconciliation reads the merged screens and registered actions. It does not add device checks, and it does not credit later waves.

### Waves 55–57 sandbox console

On this branch, Crew opens [SandboxConsole](src/SandboxConsole.tsx) with [SandboxTerminal](src/SandboxTerminal.tsx) and [LiveSandboxScreen](src/LiveSandboxScreen.tsx). Waiting runs can open the same live screen and fall back to the snapshot. The Wave 38 machine-readable row stays `partial` while real provider and device checks remain open.

## 6. Verification limits

The fixture holds its data in memory. The TypeScript tests exercise handler paths with offline responses, including stale edits, refusal and partial success. No physical device, Android emulator, legacy native editor, production pilot gateway, live provider or real server was exercised. The inventory’s historical pilot coverage is unchanged.

## 7. Machine-readable register

The coverage check reads this block. Status totals must stay equal to section 1.

```json bot-editor-react-audit
{
  "date": "2026-12-20",
  "issue": 1845,
  "auditedCommit": "e499b2c",
  "inventoryBaseline": "2d9283c7",
  "deviceVerification": true,
  "totals": {
    "entries": 77,
    "editable": 69,
    "partial": 1,
    "preserved": 3,
    "pilot_only": 0,
    "missing": 4,
    "serverPresent": 77,
    "screenPresent": 73,
    "tsComplete": 75,
    "liveReachable": 69
  },
  "entries": [
    {"id":"bot.name","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot","makeBot"]},
    {"id":"bot.handle","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"bot.description_for_bots","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"bot.instructions","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot","makeBot"]},
    {"id":"bot.ignores_space_instructions","status":"editable","screen":"partial","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"bot.readonly_metadata","status":"preserved","screen":"partial","ts":"yes","server":"yes","live":"no","actions":["bots","definition"]},
    {"id":"bot.lifecycle.create","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["newBot","makeBot","connections"]},
    {"id":"bot.lifecycle.status","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["pauseBot","resumeBot"]},
    {"id":"bot.lifecycle.parent","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["moveBot"]},
    {"id":"bot.lifecycle.duplicate","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["duplicateBot"]},
    {"id":"bot.lifecycle.remove","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["removeBot"]},
    {"id":"bot.lifecycle.export","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["exportBot"]},
    {"id":"model.connection_and_model","status":"editable","screen":"partial","ts":"yes","server":"yes","live":"yes","actions":["connections","catalog","modelOptions","updateBot","makeBot"]},
    {"id":"model.temperature","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"model.max_output_tokens","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","modelOptions","updateBot"]},
    {"id":"model.reasoning_effort","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","modelOptions","updateBot"]},
    {"id":"model.web_search","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","modelOptions","updateBot"]},
    {"id":"model.structured_output","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","modelOptions","updateBot"]},
    {"id":"model.screen_reader","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","modelOptions","updateBot"]},
    {"id":"model.fallbacks_and_chain","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","botFallbacks","updateBot","saveSandbox"]},
    {"id":"look.picture_upload","status":"editable","screen":"partial","ts":"yes","server":"yes","live":"yes","actions":["choosePortrait","updateBot"]},
    {"id":"look.picture_generate","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["botPictureOptions", "generateBotPictures", "chooseGeneratedPortrait"]},
    {"id":"look.avatar_emoji","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"look.retired_sprite_animation","status":"preserved","screen":"partial","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"look.live_avatar_simli","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","botAvatar","listSimliFaces","updateBot"]},
    {"id":"look.live_avatar_talking_avatar","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","botAvatar","updateBot"]},
    {"id":"voice.speak","status":"editable","screen":"partial","ts":"yes","server":"yes","live":"yes","actions":["definition","voiceOptions","listVoices","updateBot"]},
    {"id":"voice.live","status":"editable","screen":"partial","ts":"yes","server":"yes","live":"yes","actions":["definition","voiceOptions","listVoices","updateBot"]},
    {"id":"tools.approval_level","status":"editable","screen":"partial","ts":"yes","server":"yes","live":"yes","actions":["definition","approvals","updateBot"]},
    {"id":"tools.single_grant","status":"editable","screen":"partial","ts":"yes","server":"yes","live":"yes","actions":["tools","grant"]},
    {"id":"tools.bulk_group_grants","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["tools","grantGroup"]},
    {"id":"tools.definition_review_confirm","status":"editable","screen":"partial","ts":"yes","server":"yes","live":"yes","actions":["tools","toolChange","acceptToolChange"]},
    {"id":"rules.bot_rules_crud","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["rules","createRule","updateRule","enableRule","removeRule","ruleOptions"]},
    {"id":"rules.sentence_and_trial","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["ruleOptions","readRuleSentence","tryRules"]},
    {"id":"rules.space_rule_bot_toggle","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["rules","setSpaceRuleForBot"]},
    {"id":"rules.suggest_rules","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"memory.enabled","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"memory.initiative_allowed","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"memory.compaction","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"memory.compaction_threshold","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"memory.keep_recent_messages","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"memory.note_character_limits","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"memory.service","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"memory.search_limits","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"memory.skill_review","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"routines.crud_and_run_once","status":"editable","screen":"partial","ts":"yes","server":"yes","live":"yes","actions":["routines","createRoutine","updateRoutine","disableRoutine","removeRoutine","runRoutine","checkRoutine","timeZones","myRoutines","routineOptions"]},
    {"id":"routines.call_secret_and_options","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["routineOptions","myRoutines","createRoutine","replaceRoutineSecret"]},
    {"id":"routines.call_advanced_api_only","status":"missing","screen":"no","ts":"no","server":"yes","live":"no","actions":[]},
    {"id":"sandbox.policy_and_sharing","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","sandbox","saveSandbox"]},
    {"id":"sandbox.network_and_hosts","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","sandbox","saveSandbox"]},
    {"id":"sandbox.idle_timeout_minutes","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","sandbox","saveSandbox"]},
    {"id":"sandbox.desktop","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","sandbox","saveSandbox"]},
    {"id":"sandbox.staged_tool_grants","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["sandbox","saveSandbox","retrySandboxGrants"]},
    {"id":"sandbox.size_cpu_memory","status":"preserved","screen":"no","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"sandbox.status_and_git_links","status":"missing","screen":"partial","ts":"yes","server":"yes","live":"no","actions":["sandbox"]},
    {"id":"team.build_limits","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"limits.run_limits","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"limits.max_judged_checks","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"limits.accepts_bot_requests","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"secondary.bot_list_import","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["bots","previewBotImport","importBot"]},
    {"id":"secondary.meet_bot_onboarding","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["connections","modelProviderKinds","createModelConnection","testModelConnection","fetchCatalog","catalog","newBot","makeBot","bots","open"]},
    {"id":"secondary.space_bot_defaults","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["botDefaults","previewBotDefaultsSave","setBotDefaults","previewBotDefaults","applyBotDefaults"]},
    {"id":"secondary.space_approvals","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["approvals","setApprovals"]},
    {"id":"secondary.space_instructions","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["instructions","setInstructions","replyStyle","setReplyStyle"]},
    {"id":"secondary.space_rules","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["spaceRules","spaceRuleOptions","createSpaceRule","updateSpaceRule","removeSpaceRule"]},
    {"id":"secondary.space_voice_and_avatars","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["voiceOptions","saveVoiceSettings","sampleLiveVoice","simliSettings","saveSimliKey","deleteSimliKey","talkingAvatarSettings","saveTalkingAvatarKey","deleteTalkingAvatarKey"]},
    {"id":"secondary.space_routines","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["spaceRoutines","myRoutines","turnOffMyRoutine"]},
    {"id":"secondary.chat_rule_suggestion","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["answerRuleSuggestion"]},
    {"id":"secondary.chat_bot_notify","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["botNotify","setBotNotify"]},
    {"id":"secondary.chat_thread_model_override","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["models","choose"]},
    {"id":"secondary.chat_bot_memory_notes","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["memory","addNote","changeNote","forgetNote","restoreNote"]},
    {"id":"secondary.bot_initiative_and_plan","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["botInitiative","setBotInitiative","pauseBotInitiative","botPlan","addBotPlanEntry","changeBotPlanEntry","removeBotPlanEntry"]},
    {"id":"secondary.bot_sandbox_console","status":"partial","screen":"partial","ts":"yes","server":"yes","live":"no","actions":["screenStatus","screenFrame","screenInput","takeOver","handBack","secretCard","sendSecret"]},
    {"id":"secondary.sandbox_secrets","status":"missing","screen":"no","ts":"no","server":"yes","live":"no","actions":[]},
    {"id":"secondary.git_bot_access","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["gitOverview","startGitSignIn","checkGitSignIn","checkGitToken","connectGitAccount","disconnectGitAccount","setGitAccess","gitRepositories","botGitAccess"]},
    {"id":"secondary.connector_bot_access","status":"missing","screen":"no","ts":"yes","server":"yes","live":"no","actions":["connectors","setConnectorBots"]},
    {"id":"secondary.project_bot_scope","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["projects","getProject","editProject"]}
  ]
}
```
