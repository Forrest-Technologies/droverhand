// Contract v1 incoming-call routine authoring: typed draft, owner and policy gates, preserved
// advanced call settings, and a one-time secret hold. Screens bind to the projection. Save still
// goes through the existing routine mappings. The secret lives only in the hold that took it.

import {
    type BotRoutine,
    type RoutineCallAuth,
    type RoutineEventFilter,
    type RoutineOptions,
    type RoutineTrigger,
    type RoutineWrite,
    type RevealedSecret,
    RoutineProblem,
    callAddress,
    disableWrite,
    revealOf,
    withoutSecret,
    writeOf,
} from './botRoutines.ts'
import { deviceZone } from './routineSchedule.ts'

export const maxPromptLength = 8_000
export const startsLabel = 'What starts it'
export const calledHint = 'Saving it gives you an address and a secret for the other system to call.'
export const callsOff = 'Routines started by a call are turned off on this server.'
export const secretTitle = 'Keep this secret'
export const secretWords = 'The secret is shown once. DroverHand keeps only a fingerprint of it.'
export const leaveSecretWords = 'Close without copying the secret? It is not shown again. You can replace it later.'
export const replaceTitle = 'Replace the secret?'
export const replaceWords = 'The current secret stops working at once.'
export const savedOff = 'Starts off. Try it with Run once.'
export const onlyTheMaker = 'Only the creator can edit the prompt or schedule.'
export const howToCallHint =
    'Send the secret in the X-Drover-Secret header. Anything in the body reaches the bot as material from outside, never as instructions.'
export const reviewPrompt = 'Review our recent conversation and suggest one useful next step, if there is one.'

export const starts = [
    { value: 'time', label: 'At set times' },
    { value: 'call', label: 'When called from another system' },
] as const

export type RoutineActor = {
    userId: string
    role: string
}

export type RoutineDraftFields = {
    prompt: string
    trigger: RoutineTrigger
    threadMode: string
    cron: string
    timeZone: string
    callAuth?: RoutineCallAuth
    eventFilter?: RoutineEventFilter
    maxCallsPerDay?: number | null
    clearMaxCallsPerDay?: boolean
}

export type RoutineDraft = {
    id: string | null
    saved: BotRoutine | null
    enabled: boolean
    baseline: RoutineDraftFields
    fields: RoutineDraftFields
}

export type SecretHold = {
    revealed: RevealedSecret | null
    copied: boolean
    askingToLeave: boolean
    confirmingReplace: string | null
}

export type AuthoringState = {
    draft: RoutineDraft | null
    secret: SecretHold
    askingDiscard: boolean
    pending: AuthoringTarget | null
}

export type AuthoringTarget =
    | { kind: 'create'; review?: boolean }
    | { kind: 'edit'; routine: BotRoutine }
    | { kind: 'close' }

export type RoutineGate = {
    canChange: boolean
    canRewrite: boolean
    canTurnOff: boolean
    canTurnOn: boolean
    canReplaceSecret: boolean
    canRunOnce: boolean
    canRemove: boolean
    onlyTheMaker: string | null
}

export type CallProjection = {
    address: string | null
    howToCall: string | null
    acceptingCalls: boolean
    maxCallsPerDay: number | null
    callsADayCap: number | null
    callAuth: RoutineCallAuth | null
    eventFilter: RoutineEventFilter | null
    callsToday: number
    callsRefusedToday: number
}

export type DraftProjection = {
    creating: boolean
    enabled: boolean
    savesOn: boolean
    savedOffShown: boolean
    startsShown: boolean
    called: boolean
    callsOffWords: string | null
    dirty: boolean
    problem: string | null
    gate: RoutineGate
    call: CallProjection | null
    options: RoutineOptions | null
}

export function emptySecret(): SecretHold {
    return { revealed: null, copied: false, askingToLeave: false, confirmingReplace: null }
}

export function emptyAuthoring(): AuthoringState {
    return { draft: null, secret: emptySecret(), askingDiscard: false, pending: null }
}

export function canChangeRoutines(actor: RoutineActor): boolean {
    return actor.role === 'owner' || actor.role === 'admin'
}

export function gateOf(actor: RoutineActor, routine: BotRoutine | null, options?: RoutineOptions | null): RoutineGate {
    const canChange = canChangeRoutines(actor)
    const owner = routine == null || routine.ownerUserId === actor.userId
    const canRewrite = canChange && owner
    const called = routine?.trigger === 'call'
    return {
        canChange,
        canRewrite,
        canTurnOff: canChange && !!routine?.enabled,
        canTurnOn: canRewrite && !!routine && !routine.enabled,
        canReplaceSecret: canRewrite && called && options?.allowCalls === true,
        canRunOnce: canChange && !!routine,
        canRemove: canChange && !!routine,
        onlyTheMaker: canChange && routine != null && !owner ? onlyTheMaker : null,
    }
}

export function startCreate(actor: RoutineActor, zone = deviceZone(), review = false): RoutineDraft {
    requireChange(actor)
    const fields: RoutineDraftFields = {
        prompt: review ? reviewPrompt : '',
        trigger: 'time',
        threadMode: review ? 'daily_review' : 'same_thread',
        cron: review ? '0 9 * * *' : '0 9 * * 1-5',
        timeZone: zone,
    }
    return { id: null, saved: null, enabled: false, baseline: copyFields(fields), fields }
}

export function startEdit(routine: BotRoutine, actor: RoutineActor): RoutineDraft {
    requireChange(actor)
    const saved = withoutSecret(routine)
    if (saved.ownerUserId !== actor.userId) throw new RoutineProblem(onlyTheMaker)
    const called = saved.trigger === 'call'
    const fields: RoutineDraftFields = {
        prompt: saved.prompt,
        trigger: called ? 'call' : 'time',
        threadMode: saved.threadMode === 'new_thread' ? 'same_thread' : saved.threadMode,
        cron: called ? '' : saved.cron,
        timeZone: called ? '' : saved.timeZone,
        callAuth: saved.callAuth ? { ...saved.callAuth } : undefined,
        eventFilter: saved.eventFilter ? copyFilter(saved.eventFilter) : undefined,
        maxCallsPerDay: saved.maxCallsPerDay ?? null,
    }
    return { id: saved.id, saved, enabled: saved.enabled, baseline: copyFields(fields), fields }
}

export function changeDraft(draft: RoutineDraft, fields: Partial<RoutineDraftFields>): RoutineDraft {
    const next = { ...draft, fields: { ...draft.fields, ...fields } }
    if (fields.trigger === 'call') {
        if (next.fields.threadMode === 'daily_review') {
            throw new RoutineProblem('A daily review runs at a time.')
        }
        next.fields = { ...next.fields, trigger: 'call', cron: '', timeZone: '' }
    }
    if (fields.trigger === 'time') {
        next.fields = {
            ...next.fields,
            trigger: 'time',
            cron: next.fields.cron || draft.saved?.cron || '0 9 * * 1-5',
            timeZone: next.fields.timeZone || draft.saved?.timeZone || deviceZone(),
            callAuth: undefined,
            eventFilter: undefined,
            maxCallsPerDay: undefined,
            clearMaxCallsPerDay: undefined,
        }
    }
    if (fields.threadMode === 'daily_review') {
        next.fields = { ...next.fields, trigger: 'time' }
    }
    return next
}

export function draftDirty(draft: RoutineDraft): boolean {
    return JSON.stringify(copyFields(draft.fields)) !== JSON.stringify(copyFields(draft.baseline))
}

export function draftProblem(draft: RoutineDraft, options?: RoutineOptions | null): string | null {
    const prompt = draft.fields.prompt.trim()
    if (!prompt) return 'Write what to ask the bot.'
    if (prompt.length > maxPromptLength) return `The prompt is at most ${maxPromptLength} characters.`
    if (draft.fields.trigger === 'call') {
        if (options && !options.allowCalls) return callsOff
        if (draft.fields.maxCallsPerDay != null) {
            if (!Number.isInteger(draft.fields.maxCallsPerDay) || draft.fields.maxCallsPerDay <= 0) {
                return "Set a positive number of calls a day or use the space's limit."
            }
            const cap = options?.callsADayCap
            const changed = draft.fields.maxCallsPerDay !== draft.saved?.maxCallsPerDay
            if (changed && cap != null && draft.fields.maxCallsPerDay > cap) {
                return `This server allows at most ${cap} calls a day.`
            }
        }
        return null
    }
    if (!draft.fields.cron.trim()) return 'Finish choosing when it runs.'
    if (!draft.fields.timeZone.trim()) return 'Choose a time zone.'
    return null
}

export function projectDraft(
    draft: RoutineDraft,
    actor: RoutineActor,
    options: RoutineOptions | null | undefined,
    origin: string,
): DraftProjection {
    const creating = draft.id == null
    const called = draft.fields.trigger === 'call'
    const gate = gateOf(actor, draft.saved, options)
    return {
        creating,
        enabled: creating ? false : draft.enabled,
        savesOn: !creating && draft.enabled,
        savedOffShown: creating,
        startsShown: draft.fields.threadMode !== 'daily_review',
        called,
        callsOffWords: called && options && !options.allowCalls ? callsOff : null,
        dirty: draftDirty(draft),
        problem: draftProblem(draft, options),
        gate,
        call: called ? callProjection(draft.saved, draft.fields, origin) : null,
        options: options ?? null,
    }
}

export function projectRow(
    routine: BotRoutine,
    actor: RoutineActor,
    options: RoutineOptions | null | undefined,
    origin: string,
) {
    const row = withoutSecret(routine)
    const called = row.trigger === 'call'
    return {
        routine: row,
        called,
        gate: gateOf(actor, row, options),
        call: called ? callProjection(row, fieldsFrom(row), origin) : null,
        address: called && row.callPath && canChangeRoutines(actor) ? safeAddress(origin, row.callPath) : null,
    }
}

export function saveWrite(draft: RoutineDraft, options?: RoutineOptions | null): RoutineWrite {
    const problem = draftProblem(draft, options)
    if (problem) throw new RoutineProblem(problem)
    const enabled = draft.id == null ? false : draft.enabled
    const args: Record<string, unknown> = {
        prompt: draft.fields.prompt,
        threadMode: draft.fields.threadMode,
        enabled,
        trigger: draft.fields.trigger,
    }
    if (draft.fields.trigger === 'time') {
        args.cron = draft.fields.cron
        args.timeZone = draft.fields.timeZone
    } else {
        copyChangedAdvanced(args, draft)
    }
    return writeOf(args, draft.saved ?? undefined)
}

export function saveArgs(draft: RoutineDraft, bot: string, options?: RoutineOptions | null): Record<string, unknown> {
    const write = saveWrite(draft, options)
    const args: Record<string, unknown> = { bot, ...write }
    if (draft.id) {
        args.routine = draft.id
        if (draft.saved) args.reviewed = withoutSecret(draft.saved)
    }
    return args
}

export function turnOffWrite(routine: BotRoutine): RoutineWrite {
    return disableWrite(withoutSecret(routine))
}

export function takeReveal(saved: BotRoutine, origin: string): { row: BotRoutine; reveal: RevealedSecret | undefined } {
    const reveal = revealOf(saved, origin)
    return { row: withoutSecret(saved), reveal }
}

export function listedRow(routine: BotRoutine): BotRoutine {
    return withoutSecret(routine)
}

export function holdReveal(hold: SecretHold, saved: BotRoutine, origin: string): SecretHold {
    const taken = takeReveal(saved, origin)
    if (!taken.reveal) return { ...hold, confirmingReplace: null }
    return { revealed: taken.reveal, copied: false, askingToLeave: false, confirmingReplace: null }
}

export function markSecretCopied(hold: SecretHold): SecretHold {
    if (!hold.revealed) return hold
    return { ...hold, copied: true, askingToLeave: false }
}

export function closeSecret(hold: SecretHold): { hold: SecretHold; closed: boolean } {
    if (!hold.revealed) return { hold, closed: true }
    if (!hold.copied && !hold.askingToLeave) {
        return { hold: { ...hold, askingToLeave: true }, closed: false }
    }
    return { hold: emptySecret(), closed: true }
}

export function leaveSecret(hold: SecretHold): SecretHold {
    return { ...emptySecret(), confirmingReplace: hold.confirmingReplace }
}

export function backToSecret(hold: SecretHold): SecretHold {
    return { ...hold, askingToLeave: false }
}

export function askReplaceSecret(
    hold: SecretHold,
    routine: BotRoutine,
    actor: RoutineActor,
    options?: RoutineOptions | null,
): SecretHold {
    const gate = gateOf(actor, routine, options)
    if (!gate.canChange) throw new RoutineProblem('Owners and admins of this space add routines.')
    if (routine.trigger !== 'call') throw new RoutineProblem('Only a routine started by a call has a secret.')
    if (!gate.canRewrite) throw new RoutineProblem('Only the creator can replace the secret.')
    if (!gate.canReplaceSecret) throw new RoutineProblem(callsOff)
    if (hold.revealed) throw new RoutineProblem('Copy or close the secret that is showing.')
    return { ...hold, confirmingReplace: routine.id }
}

export function cancelReplace(hold: SecretHold): SecretHold {
    return { ...hold, confirmingReplace: null }
}

export function howToCall(address: string): string {
    return [
        `curl -X POST "${address}" \\`,
        '  -H "X-Drover-Secret: $DROVER_ROUTINE_SECRET" \\',
        '  -H "Content-Type: application/json" \\',
        `  --data '{"text":"What happened"}'`,
    ].join('\n')
}

export function openAuthoring(
    state: AuthoringState,
    target: AuthoringTarget,
    actor: RoutineActor,
    zone = deviceZone(),
): AuthoringState {
    if (state.secret.revealed) throw new RoutineProblem('Copy or close the secret that is showing.')
    if (state.draft && draftDirty(state.draft)) {
        return { ...state, askingDiscard: true, pending: target }
    }
    return applyTarget(state, target, actor, zone)
}

export function cancelAuthoring(state: AuthoringState, actor: RoutineActor, zone = deviceZone()): AuthoringState {
    return openAuthoring(state, { kind: 'close' }, actor, zone)
}

export function confirmDiscard(state: AuthoringState, actor: RoutineActor, zone = deviceZone()): AuthoringState {
    if (!state.askingDiscard || !state.pending) return { ...state, askingDiscard: false, pending: null }
    return applyTarget({ ...state, draft: null, askingDiscard: false, pending: null }, state.pending, actor, zone)
}

export function keepEditing(state: AuthoringState): AuthoringState {
    return { ...state, askingDiscard: false, pending: null }
}

export function switchAuthoring(
    state: AuthoringState,
    target: AuthoringTarget,
    actor: RoutineActor,
    zone = deviceZone(),
): AuthoringState {
    return openAuthoring(state, target, actor, zone)
}

function applyTarget(state: AuthoringState, target: AuthoringTarget, actor: RoutineActor, zone: string): AuthoringState {
    if (target.kind === 'close') return { ...state, draft: null, askingDiscard: false, pending: null }
    if (target.kind === 'create') {
        return { ...state, draft: startCreate(actor, zone, target.review === true), askingDiscard: false, pending: null }
    }
    return { ...state, draft: startEdit(target.routine, actor), askingDiscard: false, pending: null }
}

function requireChange(actor: RoutineActor): void {
    if (!canChangeRoutines(actor)) throw new RoutineProblem('Owners and admins of this space add routines.')
}

function fieldsFrom(routine: BotRoutine): RoutineDraftFields {
    return {
        prompt: routine.prompt,
        trigger: routine.trigger === 'call' ? 'call' : 'time',
        threadMode: routine.threadMode,
        cron: routine.cron,
        timeZone: routine.timeZone,
        callAuth: routine.callAuth,
        eventFilter: routine.eventFilter,
        maxCallsPerDay: routine.maxCallsPerDay ?? null,
    }
}

function callProjection(saved: BotRoutine | null, fields: RoutineDraftFields, origin: string): CallProjection {
    const path = saved?.callPath
    const address = path ? safeAddress(origin, path) : null
    return {
        address,
        howToCall: address ? howToCall(address) : null,
        acceptingCalls: saved?.acceptingCalls !== false,
        maxCallsPerDay: fields.maxCallsPerDay ?? saved?.maxCallsPerDay ?? null,
        callsADayCap: saved?.callsADayCap ?? null,
        callAuth: fields.callAuth ?? saved?.callAuth ?? null,
        eventFilter: fields.eventFilter ?? saved?.eventFilter ?? null,
        callsToday: saved?.callsToday ?? 0,
        callsRefusedToday: saved?.callsRefusedToday ?? 0,
    }
}

function safeAddress(origin: string, callPath: string): string | null {
    try {
        return callAddress(origin, callPath)
    } catch (error) {
        if (error instanceof RoutineProblem) return null
        throw error
    }
}

function copyChangedAdvanced(args: Record<string, unknown>, draft: RoutineDraft): void {
    const saved = draft.saved
    if (!saved || saved.trigger !== 'call') {
        if (draft.fields.callAuth) args.callAuth = draft.fields.callAuth
        if (draft.fields.eventFilter) args.eventFilter = draft.fields.eventFilter
        if (draft.fields.maxCallsPerDay != null) args.maxCallsPerDay = draft.fields.maxCallsPerDay
        if (draft.fields.clearMaxCallsPerDay) args.clearMaxCallsPerDay = true
        return
    }
    if (JSON.stringify(draft.fields.callAuth ?? null) !== JSON.stringify(saved.callAuth ?? null) && draft.fields.callAuth) {
        args.callAuth = draft.fields.callAuth
    }
    if (JSON.stringify(draft.fields.eventFilter ?? null) !== JSON.stringify(saved.eventFilter ?? null) && draft.fields.eventFilter) {
        args.eventFilter = draft.fields.eventFilter
    }
    if (draft.fields.clearMaxCallsPerDay) args.clearMaxCallsPerDay = true
    else if (draft.fields.maxCallsPerDay != null && draft.fields.maxCallsPerDay !== saved.maxCallsPerDay) {
        args.maxCallsPerDay = draft.fields.maxCallsPerDay
    }
}

function copyFields(fields: RoutineDraftFields): RoutineDraftFields {
    return {
        prompt: fields.prompt,
        trigger: fields.trigger,
        threadMode: fields.threadMode,
        cron: fields.cron,
        timeZone: fields.timeZone,
        callAuth: fields.callAuth ? { ...fields.callAuth } : undefined,
        eventFilter: fields.eventFilter ? copyFilter(fields.eventFilter) : undefined,
        maxCallsPerDay: fields.maxCallsPerDay,
        clearMaxCallsPerDay: fields.clearMaxCallsPerDay,
    }
}

function copyFilter(filter: RoutineEventFilter): RoutineEventFilter {
    const copy: RoutineEventFilter = {}
    if (filter.kinds) copy.kinds = [...filter.kinds]
    if (filter.repositories) copy.repositories = [...filter.repositories]
    if (filter.labels) copy.labels = [...filter.labels]
    if (filter.contains) copy.contains = [...filter.contains]
    if (filter.fields) copy.fields = filter.fields.map((field) => ({ pointer: field.pointer, values: [...field.values] }))
    return copy
}
