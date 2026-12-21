// Contract v1 bot routines: project BotScheduleResponse for the editor and space lists.
// A call secret is kept only on the answer that made it. List rows never carry it.
// Paths use the session space. Ids in the request must be UUIDs.

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'

export class RoutineProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'RoutineProblem'
    }
}

export type ThreadMode = 'same_thread' | 'only_when_needed' | 'daily_review'
export type RoutineTrigger = 'time' | 'call'

export type RoutineCallAuth = {
    preset?: string
    scheme?: string
    signatureHeader?: string
    prefix?: string
    encoding?: string
    signedContent?: string
    timestampHeader?: string
    toleranceSeconds?: number
    deliveryIdHeader?: string
    eventHeader?: string
    repositoryPointer?: string
    labelPointer?: string
    keyEncoding?: string
}

export type RoutineEventFilter = {
    kinds?: string[]
    repositories?: string[]
    labels?: string[]
    fields?: { pointer: string; values: string[] }[]
    contains?: string[]
}

export type RoutineCallRefusal = { at: string; reason: string }

/** Editor and space-list row. `callSecret` is absent unless this is the one-time reveal. */
export type BotRoutine = {
    id: string
    botId: string
    ownerUserId: string
    cron: string
    timeZone: string
    prompt: string
    threadMode: string
    enabled: boolean
    nextRunAt: string | null
    trigger: string
    lastRunId?: string
    lastRunAt?: string
    lastOutcome?: string
    lastThreadId?: string
    lastReason?: string
    callPath?: string
    callSecret?: string
    callsDay?: string
    callsToday?: number
    callsRefusedToday?: number
    callAuth?: RoutineCallAuth
    eventFilter?: RoutineEventFilter
    acceptingCalls?: boolean
    maxCallsPerDay?: number | null
    callsADayCap?: number | null
    callsStartedToday?: number
    callsFilteredToday?: number
    callsRepeatedToday?: number
    lastRefusal?: RoutineCallRefusal
}

export type RoutineWrite = {
    cron: string | null
    timeZone: string | null
    prompt: string
    threadMode: string
    enabled: boolean
    trigger: string
    callAuth?: RoutineCallAuth & { secret?: string }
    eventFilter?: RoutineEventFilter
    maxCallsPerDay?: number
    clearMaxCallsPerDay?: boolean
}

export type RoutineCheck = { problem: string | null; next: string[] }

export type RoutineOptions = {
    allowCalls: boolean
    maxCallBodyBytes: number | null
    maxCallsPerHour: number | null
    callsADayCap: number | null
}

export type RoutineRunOnce = { threadId: string; runId: string | null }

export type RoutinePage = { schedules: BotRoutine[]; next: string | null }

/** v1 delivery-log cursor. Pass a page's `next` back as `after`. */
export type RoutineDeliveryCursor = { receivedAt: string; id: string }

/** One call in the delivery log. The body, secret, and address are never present. */
export type RoutineDelivery = {
    id: string
    receivedAt: string
    eventKind: string | null
    deliveryId: string | null
    outcome: string
    reason: string | null
    bodyBytes: number
    runId: string | null
    repeatCount: number
    lastRepeatedAt: string | null
}

/** v1 `RoutineDeliveryPage`. */
export type RoutineDeliveryPage = {
    deliveries: RoutineDelivery[]
    retentionDays: number
    next: RoutineDeliveryCursor | null
}

export type TimeZoneChoice = { id: string; offsetMinutes: number }

export type RevealedSecret = { address: string; secret: string }

export function botIdOf(args: Record<string, unknown>): string {
    return idOf(args.bot, 'Choose a bot of this space.')
}

export function routineIdOf(args: Record<string, unknown>): string {
    const value = 'routineId' in args ? args.routineId : 'routine' in args ? args.routine : args.schedule
    return idOf(value, 'Choose a routine of this bot.')
}

export function afterOf(args: Record<string, unknown>): string | undefined {
    if (args.after == null || args.after === '') return undefined
    return idOf(args.after, 'Continue from a routine of this space.')
}

export function deliveryAfterOf(args: Record<string, unknown>): RoutineDeliveryCursor | undefined {
    if (args.after == null || args.after === '') return undefined
    return readDeliveryCursor(args.after)
}

export function acceptingCallsOf(args: Record<string, unknown>): boolean {
    if (typeof args.acceptingCalls !== 'boolean') {
        throw new RoutineProblem('Choose whether the routine accepts calls.')
    }
    return args.acceptingCalls
}

export function callsADayOf(args: Record<string, unknown>): number | null {
    if (!('callsADay' in args)) {
        throw new RoutineProblem("Set a positive number of calls a day or use the server's limit.")
    }
    if (args.callsADay == null) return null
    if (typeof args.callsADay !== 'number' || !Number.isInteger(args.callsADay) || args.callsADay <= 0) {
        throw new RoutineProblem("Set a positive number of calls a day or use the server's limit.")
    }
    return args.callsADay
}

export function requireRoutineConfirmed(args: Record<string, unknown>, missing: string): void {
    if (args.confirmed !== true) throw new RoutineProblem(missing)
}

export function enabledOf(args: Record<string, unknown>, fallback: boolean): boolean {
    if (!('enabled' in args) || args.enabled == null) return fallback
    if (typeof args.enabled !== 'boolean') throw new RoutineProblem('Turn the routine on or off.')
    return args.enabled
}

export function readRoutines(value: unknown): BotRoutine[] {
    if (!Array.isArray(value)) throw unreadable('routines')
    return value.map((item) => readRoutine(item, false))
}

export function readRoutine(value: unknown, revealSecret: boolean): BotRoutine {
    const record = objectOf(value, 'routine')
    const trigger = triggerOf(record.trigger)
    const threadMode = storedThreadMode(record.threadMode)
    const routine: BotRoutine = {
        id: idField(record.id, 'id'),
        botId: idField(record.botId, 'botId'),
        ownerUserId: idField(record.ownerUserId, 'ownerUserId'),
        cron: textField(record.cron, 'cron', trigger === 'call'),
        timeZone: textField(record.timeZone, 'timeZone', trigger === 'call'),
        prompt: textField(record.prompt, 'prompt', false),
        threadMode,
        enabled: boolField(record.enabled, 'enabled'),
        nextRunAt: optionalText(record.nextRunAt, 'nextRunAt'),
        trigger,
    }
    optionalId(record.lastRunId, 'lastRunId', (id) => {
        routine.lastRunId = id
    })
    optionalAssigned(record.lastRunAt, 'lastRunAt', (text) => {
        routine.lastRunAt = text
    })
    optionalAssigned(record.lastOutcome, 'lastOutcome', (text) => {
        routine.lastOutcome = text
    })
    optionalId(record.lastThreadId, 'lastThreadId', (id) => {
        routine.lastThreadId = id
    })
    optionalAssigned(record.lastReason, 'lastReason', (text) => {
        routine.lastReason = text
    })
    optionalAssigned(record.callPath, 'callPath', (text) => {
        routine.callPath = text
    })
    optionalAssigned(record.callsDay, 'callsDay', (text) => {
        routine.callsDay = text
    })
    optionalNumber(record.callsToday, 'callsToday', (count) => {
        routine.callsToday = count
    })
    optionalNumber(record.callsRefusedToday, 'callsRefusedToday', (count) => {
        routine.callsRefusedToday = count
    })
    optionalNumber(record.callsStartedToday, 'callsStartedToday', (count) => {
        routine.callsStartedToday = count
    })
    optionalNumber(record.callsFilteredToday, 'callsFilteredToday', (count) => {
        routine.callsFilteredToday = count
    })
    optionalNumber(record.callsRepeatedToday, 'callsRepeatedToday', (count) => {
        routine.callsRepeatedToday = count
    })
    if (record.acceptingCalls != null) routine.acceptingCalls = boolField(record.acceptingCalls, 'acceptingCalls')
    if ('maxCallsPerDay' in record) routine.maxCallsPerDay = optionalCount(record.maxCallsPerDay, 'maxCallsPerDay')
    if ('callsADayCap' in record) routine.callsADayCap = optionalCount(record.callsADayCap, 'callsADayCap')
    const auth = readCallAuth(record.callAuth)
    if (auth) routine.callAuth = auth
    const filter = readEventFilter(record.eventFilter)
    if (filter) routine.eventFilter = filter
    const refusal = readRefusal(record.lastRefusal)
    if (refusal) routine.lastRefusal = refusal
    if (revealSecret) {
        const secret = optionalSecret(record.callSecret)
        if (secret) routine.callSecret = secret
    }
    return routine
}

export function withoutSecret(routine: BotRoutine): BotRoutine {
    if (!('callSecret' in routine)) return routine
    const rest = { ...routine }
    delete rest.callSecret
    return rest
}

export function revealOf(routine: BotRoutine, origin: string): RevealedSecret | undefined {
    if (!routine.callSecret || !routine.callPath) return undefined
    return { address: callAddress(origin, routine.callPath), secret: routine.callSecret }
}

export function callAddress(origin: string, callPath: string): string {
    if (!callPath.startsWith('/')) throw new RoutineProblem('The server’s callPath could not be read.')
    return `${origin.replace(/\/$/, '')}${callPath}`
}

export function writeOf(args: Record<string, unknown>, current?: BotRoutine): RoutineWrite {
    const trigger = writeTrigger(args, current)
    const prompt = promptOf(args, current)
    const threadMode = threadModeOf(args, current)
    const enabled = enabledOf(args, current?.enabled ?? false)
    const write: RoutineWrite =
        trigger === 'call'
            ? { cron: null, timeZone: null, prompt, threadMode, enabled, trigger }
            : {
                  cron: cronOf(args, current),
                  timeZone: timeZoneOf(args, current),
                  prompt,
                  threadMode,
                  enabled,
                  trigger,
              }
    if (trigger === 'call') copyCallSettings(write, args)
    return write
}

export function disableWrite(routine: BotRoutine): RoutineWrite {
    return routine.trigger === 'call'
        ? {
              cron: null,
              timeZone: null,
              prompt: routine.prompt,
              threadMode: routine.threadMode,
              enabled: false,
              trigger: 'call',
          }
        : {
              cron: routine.cron,
              timeZone: routine.timeZone,
              prompt: routine.prompt,
              threadMode: routine.threadMode,
              enabled: false,
              trigger: 'time',
          }
}

export function checkOf(args: Record<string, unknown>): {
    cron: string
    timeZone: string
    scheduleId: string | null
    enabled: boolean
} {
    return {
        cron: cronOf(args),
        timeZone: timeZoneOf(args),
        scheduleId: 'routine' in args || 'schedule' in args ? routineIdOf(args) : null,
        enabled: enabledOf(args, false),
    }
}

export function readCheck(value: unknown): RoutineCheck {
    const record = objectOf(value, 'check')
    if (record.problem != null && typeof record.problem !== 'string') throw unreadable('problem')
    if (!Array.isArray(record.next) || record.next.some((item) => typeof item !== 'string' || !item)) {
        throw unreadable('next')
    }
    return { problem: typeof record.problem === 'string' ? record.problem : null, next: record.next as string[] }
}

export function readOptions(value: unknown): RoutineOptions {
    const record = objectOf(value, 'options')
    return {
        allowCalls: boolField(record.allowCalls, 'allowCalls'),
        maxCallBodyBytes: optionalCount(record.maxCallBodyBytes, 'maxCallBodyBytes'),
        maxCallsPerHour: optionalCount(record.maxCallsPerHour, 'maxCallsPerHour'),
        callsADayCap: optionalCount(record.callsADayCap, 'callsADayCap'),
    }
}

export function readRunOnce(value: unknown): RoutineRunOnce {
    const record = objectOf(value, 'run')
    return {
        threadId: idField(record.threadId, 'threadId'),
        runId: record.runId == null ? null : idField(record.runId, 'runId'),
    }
}

export function readPage(value: unknown): RoutinePage {
    const record = objectOf(value, 'page')
    return {
        schedules: readRoutines(record.schedules),
        next: record.next == null ? null : idField(record.next, 'next'),
    }
}

export function readDeliveryPage(value: unknown): RoutineDeliveryPage {
    const record = objectOf(value, 'deliveries')
    if (!Array.isArray(record.deliveries)) throw unreadable('deliveries')
    const retentionDays = optionalCount(record.retentionDays, 'retentionDays')
    if (retentionDays == null) throw unreadable('retentionDays')
    return {
        deliveries: record.deliveries.map(readDelivery),
        retentionDays,
        next: record.next == null ? null : readDeliveryCursor(record.next),
    }
}

export function readDeliveryCursor(value: unknown): RoutineDeliveryCursor {
    const record = objectOf(value, 'delivery cursor')
    if (typeof record.receivedAt !== 'string' || !record.receivedAt) throw unreadable('receivedAt')
    return { receivedAt: record.receivedAt, id: idField(record.id, 'id') }
}

function readDelivery(value: unknown): RoutineDelivery {
    const record = objectOf(value, 'delivery')
    if (typeof record.receivedAt !== 'string' || !record.receivedAt) throw unreadable('receivedAt')
    if (typeof record.outcome !== 'string' || !record.outcome) throw unreadable('outcome')
    const bodyBytes = optionalCount(record.bodyBytes, 'bodyBytes')
    const repeatCount = optionalCount(record.repeatCount, 'repeatCount')
    if (bodyBytes == null) throw unreadable('bodyBytes')
    if (repeatCount == null) throw unreadable('repeatCount')
    return {
        id: idField(record.id, 'id'),
        receivedAt: record.receivedAt,
        eventKind: optionalText(record.eventKind, 'eventKind'),
        deliveryId: optionalText(record.deliveryId, 'deliveryId'),
        outcome: record.outcome,
        reason: optionalText(record.reason, 'reason'),
        bodyBytes,
        runId: record.runId == null ? null : idField(record.runId, 'runId'),
        repeatCount,
        lastRepeatedAt: optionalText(record.lastRepeatedAt, 'lastRepeatedAt'),
    }
}

export function readTimeZones(value: unknown): TimeZoneChoice[] {
    if (!Array.isArray(value)) throw unreadable('time zones')
    return value.map((item) => {
        const record = objectOf(item, 'time zone')
        if (typeof record.id !== 'string' || !record.id) throw unreadable('id')
        if (typeof record.offsetMinutes !== 'number' || !Number.isInteger(record.offsetMinutes)) {
            throw unreadable('offsetMinutes')
        }
        return { id: record.id, offsetMinutes: record.offsetMinutes }
    })
}

export function refuseCalls(options: RoutineOptions, trigger: string): void {
    if (trigger === 'call' && !options.allowCalls) {
        throw new RoutineProblem('Routines started by a call are turned off on this server.')
    }
}

function writeTrigger(args: Record<string, unknown>, current?: BotRoutine): RoutineTrigger {
    const value = 'trigger' in args && args.trigger != null ? args.trigger : (current?.trigger ?? 'time')
    if (value === 'time' || value === 'call') return value
    throw new RoutineProblem('Choose time or call for what starts the routine.')
}

function promptOf(args: Record<string, unknown>, current?: BotRoutine): string {
    const value = 'prompt' in args ? args.prompt : current?.prompt
    if (typeof value !== 'string' || !value.trim()) throw new RoutineProblem('Write what to ask the bot.')
    return value
}

function threadModeOf(args: Record<string, unknown>, current?: BotRoutine): string {
    const value = 'threadMode' in args && args.threadMode != null ? args.threadMode : (current?.threadMode ?? 'same_thread')
    if (value === 'new_thread') return 'same_thread'
    if (value === 'same_thread' || value === 'only_when_needed' || value === 'daily_review') return value
    throw new RoutineProblem('Choose where the routine answers.')
}

function cronOf(args: Record<string, unknown>, current?: BotRoutine): string {
    const value = 'cron' in args ? args.cron : current?.cron
    if (typeof value !== 'string' || !value.trim()) throw new RoutineProblem('Finish choosing when it runs.')
    return value.trim()
}

function timeZoneOf(args: Record<string, unknown>, current?: BotRoutine): string {
    const value = 'timeZone' in args ? args.timeZone : current?.timeZone
    if (typeof value !== 'string' || !value.trim()) throw new RoutineProblem('Choose a time zone.')
    return value.trim()
}

function copyCallSettings(write: RoutineWrite, args: Record<string, unknown>): void {
    if ('callAuth' in args && args.callAuth != null) write.callAuth = callAuthWrite(args.callAuth)
    if ('eventFilter' in args && args.eventFilter != null) write.eventFilter = eventFilterWrite(args.eventFilter)
    if ('maxCallsPerDay' in args && args.maxCallsPerDay != null) {
        if (typeof args.maxCallsPerDay !== 'number' || !Number.isInteger(args.maxCallsPerDay) || args.maxCallsPerDay <= 0) {
            throw new RoutineProblem('Set a positive number of calls a day or use the space\'s limit.')
        }
        write.maxCallsPerDay = args.maxCallsPerDay
    }
    if (args.clearMaxCallsPerDay === true) write.clearMaxCallsPerDay = true
}

function callAuthWrite(value: unknown): RoutineCallAuth & { secret?: string } {
    const record = objectOf(value, 'callAuth')
    const auth: RoutineCallAuth & { secret?: string } = {}
    assignText(record, 'preset', (text) => {
        auth.preset = text
    })
    assignText(record, 'scheme', (text) => {
        auth.scheme = text
    })
    assignText(record, 'signatureHeader', (text) => {
        auth.signatureHeader = text
    })
    assignText(record, 'prefix', (text) => {
        auth.prefix = text
    })
    assignText(record, 'encoding', (text) => {
        auth.encoding = text
    })
    assignText(record, 'signedContent', (text) => {
        auth.signedContent = text
    })
    assignText(record, 'timestampHeader', (text) => {
        auth.timestampHeader = text
    })
    assignText(record, 'deliveryIdHeader', (text) => {
        auth.deliveryIdHeader = text
    })
    assignText(record, 'eventHeader', (text) => {
        auth.eventHeader = text
    })
    assignText(record, 'repositoryPointer', (text) => {
        auth.repositoryPointer = text
    })
    assignText(record, 'labelPointer', (text) => {
        auth.labelPointer = text
    })
    assignText(record, 'keyEncoding', (text) => {
        auth.keyEncoding = text
    })
    if (record.toleranceSeconds != null) {
        if (typeof record.toleranceSeconds !== 'number' || !Number.isInteger(record.toleranceSeconds)) {
            throw unreadable('toleranceSeconds')
        }
        auth.toleranceSeconds = record.toleranceSeconds
    }
    const secret = optionalSecret(record.secret)
    if (secret) auth.secret = secret
    return auth
}

function eventFilterWrite(value: unknown): RoutineEventFilter {
    const filter = readEventFilter(value)
    if (!filter) throw unreadable('eventFilter')
    return filter
}

function readCallAuth(value: unknown): RoutineCallAuth | undefined {
    if (value == null) return undefined
    const record = objectOf(value, 'callAuth')
    const auth: RoutineCallAuth = {}
    assignText(record, 'preset', (text) => {
        auth.preset = text
    })
    assignText(record, 'scheme', (text) => {
        auth.scheme = text
    })
    assignText(record, 'signatureHeader', (text) => {
        auth.signatureHeader = text
    })
    assignText(record, 'prefix', (text) => {
        auth.prefix = text
    })
    assignText(record, 'encoding', (text) => {
        auth.encoding = text
    })
    assignText(record, 'signedContent', (text) => {
        auth.signedContent = text
    })
    assignText(record, 'timestampHeader', (text) => {
        auth.timestampHeader = text
    })
    assignText(record, 'deliveryIdHeader', (text) => {
        auth.deliveryIdHeader = text
    })
    assignText(record, 'eventHeader', (text) => {
        auth.eventHeader = text
    })
    assignText(record, 'repositoryPointer', (text) => {
        auth.repositoryPointer = text
    })
    assignText(record, 'labelPointer', (text) => {
        auth.labelPointer = text
    })
    assignText(record, 'keyEncoding', (text) => {
        auth.keyEncoding = text
    })
    if (record.toleranceSeconds != null) {
        if (typeof record.toleranceSeconds !== 'number' || !Number.isInteger(record.toleranceSeconds)) {
            throw unreadable('toleranceSeconds')
        }
        auth.toleranceSeconds = record.toleranceSeconds
    }
    return auth
}

function readEventFilter(value: unknown): RoutineEventFilter | undefined {
    if (value == null) return undefined
    const record = objectOf(value, 'eventFilter')
    const filter: RoutineEventFilter = {}
    if (record.kinds != null) filter.kinds = stringList(record.kinds, 'kinds')
    if (record.repositories != null) filter.repositories = stringList(record.repositories, 'repositories')
    if (record.labels != null) filter.labels = stringList(record.labels, 'labels')
    if (record.contains != null) filter.contains = stringList(record.contains, 'contains')
    if (record.fields != null) {
        if (!Array.isArray(record.fields)) throw unreadable('fields')
        filter.fields = record.fields.map((item) => {
            const field = objectOf(item, 'field')
            if (typeof field.pointer !== 'string' || !field.pointer) throw unreadable('pointer')
            return { pointer: field.pointer, values: stringList(field.values, 'values') }
        })
    }
    return filter
}

function readRefusal(value: unknown): RoutineCallRefusal | undefined {
    if (value == null) return undefined
    const record = objectOf(value, 'lastRefusal')
    if (typeof record.at !== 'string' || !record.at) throw unreadable('at')
    if (typeof record.reason !== 'string' || !record.reason) throw unreadable('reason')
    return { at: record.at, reason: record.reason }
}

function storedThreadMode(value: unknown): string {
    if (value === 'new_thread') return 'same_thread'
    if (typeof value !== 'string' || !value) throw unreadable('threadMode')
    return value
}

function triggerOf(value: unknown): string {
    if (value == null || value === '') return 'time'
    if (typeof value !== 'string' || !value) throw unreadable('trigger')
    return value
}

function idOf(value: unknown, missing: string): string {
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) throw new RoutineProblem(missing)
    return value
}

function idField(value: unknown, name: string): string {
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) throw unreadable(name)
    return value
}

function textField(value: unknown, name: string, allowEmpty: boolean): string {
    if (typeof value !== 'string') throw unreadable(name)
    if (!allowEmpty && !value && name === 'prompt') throw unreadable(name)
    return value
}

function boolField(value: unknown, name: string): boolean {
    if (typeof value !== 'boolean') throw unreadable(name)
    return value
}

function optionalText(value: unknown, name: string): string | null {
    if (value == null) return null
    if (typeof value !== 'string' || !value) throw unreadable(name)
    return value
}

function optionalCount(value: unknown, name: string): number | null {
    if (value == null) return null
    if (typeof value !== 'number' || !Number.isInteger(value)) throw unreadable(name)
    return value
}

function optionalSecret(value: unknown): string | undefined {
    if (value == null || value === '') return undefined
    if (typeof value !== 'string') throw unreadable('callSecret')
    return value
}

function optionalId(value: unknown, name: string, assign: (id: string) => void): void {
    if (value == null) return
    assign(idField(value, name))
}

function optionalAssigned(value: unknown, name: string, assign: (text: string) => void): void {
    if (value == null) return
    if (typeof value !== 'string' || !value) throw unreadable(name)
    assign(value)
}

function optionalNumber(value: unknown, name: string, assign: (count: number) => void): void {
    if (value == null) return
    if (typeof value !== 'number' || !Number.isInteger(value)) throw unreadable(name)
    assign(value)
}

function assignText(record: Record<string, unknown>, name: string, assign: (text: string) => void): void {
    if (record[name] == null) return
    if (typeof record[name] !== 'string') throw unreadable(name)
    assign(record[name] as string)
}

function stringList(value: unknown, name: string): string[] {
    if (!Array.isArray(value) || value.some((item) => typeof item !== 'string')) throw unreadable(name)
    return value as string[]
}

function objectOf(value: unknown, name: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(name)
    return value as Record<string, unknown>
}

function unreadable(field: string): RoutineProblem {
    return new RoutineProblem(`The server’s ${field} could not be read.`)
}
