# Bot editor React reachability audit

Date: 2026-12-18  
Issue: `#1841`  
Audited commit: `5af61062` (`feat/react-wave-three` plus portrait mapping f3173ada and guarded actions 31990238, with subsequent model, voice, rule routine and sandbox registrations)<br>
Inventory: [bot-editor-inventory.json](bot-editor-inventory.json) (74 entries; inventory baseline remains `2d9283c7`)  
Prior matrix: [bot-editor-parity.md](bot-editor-parity.md)  
Coverage check: [tests/bot-editor-react-audit.test.mjs](tests/bot-editor-react-audit.test.mjs)

This audit reads current React screens, registered TypeScript actions on `createApiTransport`, and the current server/OpenAPI snapshot. It does not change the inventory, the parity matrix, or the design note.

**Device and browser verification: not done.** No simulator, emulator, physical device, or live browser session was opened for this audit. Screen reachability below means the control is mounted from `App.tsx` in source. Live-host reachability means every gateway action that screen calls is listed in `implementedActions`. Production `index.js` still registers `pilotRequest`; Apple and Android live entries register `createApiTransport` and reject any action that is not in that list.

## 1. Totals

| Status | Count | Meaning |
| --- | ---: | --- |
| `editable` | 23 | A current React screen can change it, and every action that screen needs is registered on `createApiTransport`. |
| `preserved` | 23 | The TypeScript definition save keeps the stored value. No current screen edits it. Some rows still show a read-only summary. |
| `pilot_only` | 2 | A current React screen uses it, but at least one required action is missing from `implementedActions`, so Apple/Android live hosts fail closed. |
| `missing` | 26 | No current React screen performs the inventoried job, and the TypeScript client does not preserve a dedicated write path for it. |
| **Total** | **74** | Every inventory ID is classified once. |

Reachability across the same 74 entries:

| Reach | Count |
| --- | ---: |
| Server OpenAPI operation still present | 74 |
| Current React screen present (`yes` or `partial`) | 35 |
| All required TypeScript actions registered | 56 |
| Reachable on a live `createApiTransport` host | 23 |

`pilotCoverage.status` in the inventory is the older `2d9283c7` snapshot. It is not reused as the current status.

## 2. How status was decided

1. **Screen.** `App.tsx` mounts Crew, Tools, Preferences, Chat/Options, SideChats/BotRecords, and ProjectView. A control counts only if that tree renders it.
2. **TypeScript actions.** `client/src/actions.ts` `implementedActions` is the live-host allow-list. An action that exists only on `pilotRequest` is not registered.
3. **Server.** Each inventory OpenAPI operation was checked against `contracts/openapi/v1.json` and the matching endpoint maps. All 74 entries still have their listed operations.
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
| `bot.lifecycle.remove` | missing | no | yes | no | `removeBot` requires an explicit choice for children. No confirmation screen yet. |
| `bot.lifecycle.export` | missing | no | no | no | Server `ExportBot` remains. No React control. |
| `model.connection_and_model` | editable | partial | yes | yes | Connection list, per-connection `catalog`, manual id. No space-wide picker, favorites, or SpaceDefaultMark. |
| `model.temperature` | editable | yes | yes | yes | Response limits; decimal comma and `0` accepted in `crewTree.modelLimits`. |
| `model.max_output_tokens` | editable | partial | yes | yes | Field validates `1..1,000,000`. No known-model max hint. |
| `model.reasoning_effort` | preserved | no | yes | no | No bot-editor control. Unchanged `modelSettings` is sent as `null`. A temperature/token edit copies saved `reasoningEffort`. |
| `model.web_search` | preserved | no | yes | no | Same preservation path as reasoning effort. Per-thread override is a different inventory row. |
| `model.structured_output` | preserved | no | yes | no | Same preservation path. |
| `model.screen_reader` | preserved | no | yes | no | Lives on `sandboxSettings`. Unchanged sandbox settings stay `null` on save. |
| `model.fallbacks_and_chain` | preserved | no | yes | no | TypeScript merge keeps `fallbacks` and `useSpaceFallbacks`. Native `BotDraft` still omits them. |
| `look.picture_upload` | editable | partial | yes | yes | Requires a host file picker and binary transfer. Apple and Android supply these ports. Android device verification remains pending. The server crops the image. |
| `look.picture_generate` | missing | no | no | no | Server look options/generate remain. No React control. |
| `look.avatar_emoji` | editable | yes | yes | yes | Look symbol presets and custom input. Hidden when `sheetFileId` or `liveFace` is set. |
| `look.retired_sprite_animation` | preserved | partial | yes | no | Look editor stays closed when `sheetFileId` is set. Save copies the stored sheet. Create/start/accept remain `410 Gone`. |
| `look.live_avatar_simli` | preserved | partial | yes | no | Avatar section reports whether a live face is configured. No Simli id or face list. Save sends `simliFaceId: null` unless edited. |
| `look.live_avatar_talking_avatar` | preserved | partial | yes | no | Same read-only live-face notice. No Talking Avatar id field. |
| `voice.speak` | preserved | partial | yes | no | Voice section opens space defaults only. Bot `voice` is sent as `null` unless edited. |
| `voice.live` | preserved | partial | yes | no | Same as speak. |
| `tools.approval_level` | editable | partial | yes | yes | Approvals section filters by server floor and space lock. Ancestor ceiling is still absent from `GET /definition`. |
| `tools.single_grant` | editable | partial | yes | yes | Tools list and `grant`. Ceiling text is shown. Off/Ask/Allow stay tappable; `refuseGrant` rejects a ceiling or `alwaysAsks` breach on save. No grouping. |
| `tools.bulk_group_grants` | missing | no | no | no | Server `SetBotToolGrants` remains. No React control. |
| `tools.definition_review_confirm` | missing | partial | yes | no | `toolChange` and `acceptToolChange` are registered. Tools and Connections still lack a comparison and acceptance control. |
| `rules.bot_rules_crud` | missing | no | yes | no | Server rule routes remain. No Rules section. |
| `rules.sentence_and_trial` | missing | no | yes | no | Server sentence/trial routes remain. |
| `rules.space_rule_bot_toggle` | missing | no | yes | no | Server `SetSpaceRuleForBot` remains. |
| `rules.suggest_rules` | editable | yes | yes | yes | Memory and initiative switch. Native still hides this toggle. |
| `memory.enabled` | editable | partial | yes | yes | Personal memory switch. No SpaceDefaultMark. Locks load fail-open from `/bot-defaults`. |
| `memory.initiative_allowed` | editable | yes | yes | yes | Allow initiative switch. |
| `memory.compaction` | preserved | no | yes | no | Copied when `memorySettings` is sent because memory enabled changed. |
| `memory.compaction_threshold` | preserved | no | yes | no | Same memory merge. |
| `memory.keep_recent_messages` | preserved | no | yes | no | Same memory merge. |
| `memory.note_character_limits` | preserved | no | yes | no | Same memory merge. |
| `routines.crud_and_run_once` | missing | no | yes | no | Server schedule routes remain, including member `404` via `hideFromOtherMembers`. |
| `routines.call_secret_and_options` | missing | no | yes | no | Server call-secret routes remain. |
| `routines.call_advanced_api_only` | missing | no | no | no | Server call-auth/filter/delivery routes remain. |
| `sandbox.policy_and_sharing` | preserved | partial | yes | no | Team prints `sandboxPolicy`. Sharing is not shown. Policy is sent as `null` unless edited. |
| `sandbox.network_and_hosts` | preserved | no | yes | no | Unchanged `sandboxSettings` stay `null`. |
| `sandbox.idle_timeout_minutes` | preserved | no | yes | no | Same sandbox merge. |
| `sandbox.desktop` | preserved | no | yes | no | Same sandbox merge. |
| `sandbox.staged_tool_grants` | missing | no | yes | no | No staged sandbox/screen grant UI. |
| `sandbox.size_cpu_memory` | preserved | no | yes | no | Merge keeps `size`, `cpu`, `memoryMb`. |
| `sandbox.status_and_git_links` | missing | no | yes | no | No sandbox status or Git summary on the editor. |
| `team.build_limits` | preserved | no | yes | no | `buildLimits` sent as `null` unless edited. |
| `limits.run_limits` | preserved | no | yes | no | `runLimits` sent as `null` unless edited. |
| `limits.max_judged_checks` | preserved | no | yes | no | Copied when `runLimits` is sent. |
| `limits.accepts_bot_requests` | editable | yes | yes | yes | Memory and initiative switch. |
| `secondary.bot_list_import` | missing | partial | no | no | Crew lists bots through `bots`. There is no import or preview. |
| `secondary.meet_bot_onboarding` | missing | no | no | no | Empty crew asks an admin to add a bot. No MeetBot flow. |
| `secondary.space_bot_defaults` | missing | no | no | no | Editor loads defaults only as fail-open locks. No Bot Defaults screen. |
| `secondary.space_approvals` | editable | yes | yes | yes | Settings Approvals. `approvals` and `setApprovals`. |
| `secondary.space_instructions` | editable | yes | yes | yes | Settings can load and save shared instructions and reply style. |
| `secondary.space_rules` | missing | no | no | no | Server space-rule routes remain. |
| `secondary.space_voice_and_avatars` | missing | partial | partial | no | Space voice options are read-only. Voice and avatar configuration writes are missing. |
| `secondary.space_routines` | missing | no | yes | no | No space or mine routine lists. |
| `secondary.chat_rule_suggestion` | missing | no | no | no | Chat has no rule-suggestion card. |
| `secondary.chat_bot_notify` | missing | no | no | no | Chat has no per-bot notify toggle. |
| `secondary.chat_thread_model_override` | pilot_only | yes | no | no | Chat settings Options calls `models` and `choose`. Neither is registered. |
| `secondary.chat_bot_memory_notes` | editable | yes | yes | yes | Memory can load, add, change, forget and restore notes. Show in chat still requires thread. |
| `secondary.bot_initiative_and_plan` | missing | no | no | no | No initiative or plan screen. |
| `secondary.bot_sandbox_console` | missing | no | no | no | No sandbox console. |
| `secondary.sandbox_secrets` | missing | no | no | no | Server sandbox-secret routes remain. No UI in Native or React. |
| `secondary.git_bot_access` | missing | no | no | no | No Git access screen. |
| `secondary.connector_bot_access` | missing | no | no | no | No computer allowed-bots screen. |
| `secondary.project_bot_scope` | pilot_only | yes | no | no | ProjectView assigns bots through `getProject` / `editProject` / `projects`. None are registered. |

## 4. Biggest daily-use gaps

These are the gaps that block ordinary admin and member work on a live TypeScript host, ordered by how often the shipped editor is used:

1. **Remove a bot.** The crew list can create, pause, move, and duplicate. It cannot delete. A mistaken bot stays until another client removes it.
2. **Accept a changed MCP tool.** Tools and Connections mark Needs review. Nobody can confirm the new definition, so those tools stay gated.
3. **Rules.** There is no bot-rule list, sentence draft, trial, or space-rule opt-out. Suggest-rules can be turned off, but the rules themselves cannot be managed.
4. **Routines.** Time and call routines have transport coverage including member `404` tests. Editor controls are missing.
5. **Live-host holes on screens that already exist.** Per-thread model override and project bot scope still call unregistered actions. On Apple/Android live transport those screens fail closed even though the UI is present.
6. **Model capability settings.** Reasoning effort, web search, structured output, and screen reader cannot be set on the bot. Thread override covers effort and search only on the pilot gateway.
7. **Sandbox, voice overrides, compaction, and run/build limits.** Values survive a TypeScript save, but an admin cannot change them here.
8. **Space Bot Defaults and first-run MeetBot.** New bots do not inherit the defaults screen, and an empty space has no guided first bot.

Secondary paths that members use every day — thread model and project bot scope — are present as screens and still pilot-only on the live transport.

## 5. Sequencing

Keep the inventory slices, and put live-host holes on already-drawn screens first so daily work does not depend on `pilotRequest`.

1. **Close live-host holes on existing screens.** Map `models` / `choose`, and project read/write. Until then, treat those two `pilot_only` rows as unreachable on Apple/Android live entries.
2. **Finish S1 safety.** Add guarded remove (`beneath=remove|keep`), inline space-instruction preview, empty-instruction create, tool reload after move, and MeetBot. Keep the TypeScript lossless round-trip; do not copy the native fallback wipe.
3. **Finish S3 grants.** Disable grant buttons above the ceiling, group tools, add bulk `PUT /tools`, and add definition review with hash confirm.
4. **S8 rules, then S9 routines and remaining secondary screens.** These are high-frequency admin jobs and still missing screens.
5. **S2 capability fields, S5 memory/limits, S6 bot voice, S4 look generation and live avatars, S7 sandbox.** Preservation already protects stored values; editing can follow after the daily-use holes close.

Do not treat this document as editor-slice completion. `#1841` still owns the inventory; `#1845` still owns the editor design.

## 6. What was not checked

- No device, simulator, emulator, or browser run.
- No live server call from this audit.
- No native Uno editor session.
- Production `index.js` still uses `pilotRequest`; this audit did not exercise that gateway.
- Inventory `pilotCoverage` was not rewritten.

## 7. Machine-readable register

The coverage check reads this block. Status totals must stay equal to section 1.

```json bot-editor-react-audit
{
  "date": "2026-12-18",
  "issue": 1841,
  "auditedCommit": "5af61062",
  "inventoryBaseline": "2d9283c7",
  "deviceVerification": false,
  "totals": {
    "entries": 74,
    "editable": 23,
    "preserved": 23,
    "pilot_only": 2,
    "missing": 26,
    "serverPresent": 74,
    "screenPresent": 35,
    "tsComplete": 56,
    "liveReachable": 23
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
    {"id":"bot.lifecycle.remove","status":"missing","screen":"no","ts":"yes","server":"yes","live":"no","actions":["removeBot"]},
    {"id":"bot.lifecycle.export","status":"missing","screen":"no","ts":"no","server":"yes","live":"no","actions":[]},
    {"id":"model.connection_and_model","status":"editable","screen":"partial","ts":"yes","server":"yes","live":"yes","actions":["connections","catalog","updateBot","makeBot"]},
    {"id":"model.temperature","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"model.max_output_tokens","status":"editable","screen":"partial","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"model.reasoning_effort","status":"preserved","screen":"no","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"model.web_search","status":"preserved","screen":"no","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"model.structured_output","status":"preserved","screen":"no","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"model.screen_reader","status":"preserved","screen":"no","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"model.fallbacks_and_chain","status":"preserved","screen":"no","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"look.picture_upload","status":"editable","screen":"partial","ts":"yes","server":"yes","live":"yes","actions":["choosePortrait","updateBot"]},
    {"id":"look.picture_generate","status":"missing","screen":"no","ts":"no","server":"yes","live":"no","actions":[]},
    {"id":"look.avatar_emoji","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"look.retired_sprite_animation","status":"preserved","screen":"partial","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"look.live_avatar_simli","status":"preserved","screen":"partial","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"look.live_avatar_talking_avatar","status":"preserved","screen":"partial","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"voice.speak","status":"preserved","screen":"partial","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"voice.live","status":"preserved","screen":"partial","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"tools.approval_level","status":"editable","screen":"partial","ts":"yes","server":"yes","live":"yes","actions":["definition","approvals","updateBot"]},
    {"id":"tools.single_grant","status":"editable","screen":"partial","ts":"yes","server":"yes","live":"yes","actions":["tools","grant"]},
    {"id":"tools.bulk_group_grants","status":"missing","screen":"no","ts":"no","server":"yes","live":"no","actions":[]},
    {"id":"tools.definition_review_confirm","status":"missing","screen":"partial","ts":"yes","server":"yes","live":"no","actions":["tools","toolChange","acceptToolChange"]},
    {"id":"rules.bot_rules_crud","status":"missing","screen":"no","ts":"yes","server":"yes","live":"no","actions":["rules","createRule","updateRule","enableRule","removeRule"]},
    {"id":"rules.sentence_and_trial","status":"missing","screen":"no","ts":"yes","server":"yes","live":"no","actions":["ruleOptions","readRuleSentence","tryRules"]},
    {"id":"rules.space_rule_bot_toggle","status":"missing","screen":"no","ts":"yes","server":"yes","live":"no","actions":["setSpaceRuleForBot"]},
    {"id":"rules.suggest_rules","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"memory.enabled","status":"editable","screen":"partial","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"memory.initiative_allowed","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"memory.compaction","status":"preserved","screen":"no","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"memory.compaction_threshold","status":"preserved","screen":"no","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"memory.keep_recent_messages","status":"preserved","screen":"no","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"memory.note_character_limits","status":"preserved","screen":"no","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"routines.crud_and_run_once","status":"missing","screen":"no","ts":"yes","server":"yes","live":"no","actions":["routines","createRoutine","updateRoutine","disableRoutine","removeRoutine","runRoutine"]},
    {"id":"routines.call_secret_and_options","status":"missing","screen":"no","ts":"yes","server":"yes","live":"no","actions":["routineOptions","replaceRoutineSecret"]},
    {"id":"routines.call_advanced_api_only","status":"missing","screen":"no","ts":"no","server":"yes","live":"no","actions":[]},
    {"id":"sandbox.policy_and_sharing","status":"preserved","screen":"partial","ts":"yes","server":"yes","live":"no","actions":["definition"]},
    {"id":"sandbox.network_and_hosts","status":"preserved","screen":"no","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"sandbox.idle_timeout_minutes","status":"preserved","screen":"no","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"sandbox.desktop","status":"preserved","screen":"no","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"sandbox.staged_tool_grants","status":"missing","screen":"no","ts":"yes","server":"yes","live":"no","actions":["sandbox","saveSandbox","retrySandboxGrants"]},
    {"id":"sandbox.size_cpu_memory","status":"preserved","screen":"no","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"sandbox.status_and_git_links","status":"missing","screen":"no","ts":"yes","server":"yes","live":"no","actions":["sandbox"]},
    {"id":"team.build_limits","status":"preserved","screen":"no","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"limits.run_limits","status":"preserved","screen":"no","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"limits.max_judged_checks","status":"preserved","screen":"no","ts":"yes","server":"yes","live":"no","actions":["definition","updateBot"]},
    {"id":"limits.accepts_bot_requests","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["definition","updateBot"]},
    {"id":"secondary.bot_list_import","status":"missing","screen":"partial","ts":"no","server":"yes","live":"no","actions":["bots"]},
    {"id":"secondary.meet_bot_onboarding","status":"missing","screen":"no","ts":"no","server":"yes","live":"no","actions":[]},
    {"id":"secondary.space_bot_defaults","status":"missing","screen":"no","ts":"no","server":"yes","live":"no","actions":[]},
    {"id":"secondary.space_approvals","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["approvals","setApprovals"]},
    {"id":"secondary.space_instructions","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["instructions","setInstructions","replyStyle","setReplyStyle"]},
    {"id":"secondary.space_rules","status":"missing","screen":"no","ts":"no","server":"yes","live":"no","actions":[]},
    {"id":"secondary.space_voice_and_avatars","status":"missing","screen":"partial","ts":"partial","server":"yes","live":"no","actions":["voiceOptions"]},
    {"id":"secondary.space_routines","status":"missing","screen":"no","ts":"yes","server":"yes","live":"no","actions":["spaceRoutines","myRoutines","turnOffMyRoutine"]},
    {"id":"secondary.chat_rule_suggestion","status":"missing","screen":"no","ts":"no","server":"yes","live":"no","actions":[]},
    {"id":"secondary.chat_bot_notify","status":"missing","screen":"no","ts":"no","server":"yes","live":"no","actions":[]},
    {"id":"secondary.chat_thread_model_override","status":"pilot_only","screen":"yes","ts":"no","server":"yes","live":"no","actions":["models","choose"]},
    {"id":"secondary.chat_bot_memory_notes","status":"editable","screen":"yes","ts":"yes","server":"yes","live":"yes","actions":["memory","addNote","changeNote","forgetNote","restoreNote"]},
    {"id":"secondary.bot_initiative_and_plan","status":"missing","screen":"no","ts":"no","server":"yes","live":"no","actions":[]},
    {"id":"secondary.bot_sandbox_console","status":"missing","screen":"no","ts":"no","server":"yes","live":"no","actions":[]},
    {"id":"secondary.sandbox_secrets","status":"missing","screen":"no","ts":"no","server":"yes","live":"no","actions":[]},
    {"id":"secondary.git_bot_access","status":"missing","screen":"no","ts":"no","server":"yes","live":"no","actions":[]},
    {"id":"secondary.connector_bot_access","status":"missing","screen":"no","ts":"no","server":"yes","live":"no","actions":[]},
    {"id":"secondary.project_bot_scope","status":"pilot_only","screen":"yes","ts":"no","server":"yes","live":"no","actions":["projects","getProject","editProject"]}
  ]
}
```
