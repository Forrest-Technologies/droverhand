import { ApiError } from './http.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import {
    acceptingCallsOf,
    afterOf,
    botIdOf,
    callsADayOf,
    checkOf,
    deliveryAfterOf,
    disableWrite,
    readCheck,
    readDeliveryPage,
    readOptions,
    readPage,
    readRoutine,
    readRoutines,
    readRunOnce,
    readTimeZones,
    refuseCalls,
    requireRoutineConfirmed,
    routineIdOf,
    withoutSecret,
    writeOf,
    type BotRoutine,
    type RoutineDeliveryCursor,
} from './botRoutines.ts'

export const botRoutineActions = [
    'routines',
    'createRoutine',
    'updateRoutine',
    'disableRoutine',
    'removeRoutine',
    'runRoutine',
    'checkRoutine',
    'routineOptions',
    'replaceRoutineSecret',
    'routineDeliveries',
    'setRoutineAcceptingCalls',
    'setRoutineCallLimit',
    'timeZones',
    'myRoutines',
    'turnOffMyRoutine',
    'spaceRoutines',
] as const

export async function handleBotRoutines(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    if (action === 'timeZones') {
        return readTimeZones(await call(http, 'GET', '/api/time-zones'))
    }
    if (action === 'myRoutines') {
        return readRoutines(await call(http, 'GET', spacePath(http, '/schedules/mine'))).map(withoutSecret)
    }
    if (action === 'turnOffMyRoutine') {
        const routineId = routineIdOf(args)
        if (args.reviewed) {
            const mine = readRoutines(await call(http, 'GET', spacePath(http, '/schedules/mine')))
            const current = mine.find((row) => row.id === routineId)
            if (!current || !current.enabled || JSON.stringify(args.reviewed) !== JSON.stringify(withoutSecret(current))) {
                throw new ApiError(409, 'Your routine changed. Reload before turning it off.')
            }
        }
        return withoutSecret(
            readRoutine(
                await call(http, 'POST', spacePath(http, `/schedules/mine/${encodeURIComponent(routineId)}/turn-off`)),
                false,
            ),
        )
    }
    if (action === 'spaceRoutines') {
        return listSpaceRoutines(http, afterOf(args))
    }
    if (action === 'setRoutineCallLimit') {
        requireRoutineConfirmed(args, 'Confirm the space call limit first.')
        await call(http, 'PUT', spacePath(http, '/schedules/call-limit'), { maxCallsPerDay: callsADayOf(args) })
        return undefined
    }
    const botId = botIdOf(args)
    if (action === 'routines') {
        return readRoutines(await call(http, 'GET', botPath(http, botId, '/schedules'))).map(withoutSecret)
    }
    if (action === 'routineOptions') {
        return readOptions(await call(http, 'GET', botPath(http, botId, '/schedules/options')))
    }
    if (action === 'checkRoutine') {
        return readCheck(await call(http, 'POST', botPath(http, botId, '/schedules/check'), checkOf(args)))
    }
    if (action === 'createRoutine') {
        const body = writeOf({ ...args, enabled: false })
        if (body.trigger === 'call') {
            refuseCalls(readOptions(await call(http, 'GET', botPath(http, botId, '/schedules/options'))), body.trigger)
        }
        return revealOnce(await call(http, 'POST', botPath(http, botId, '/schedules'), body))
    }
    if (action === 'updateRoutine') {
        const routineId = routineIdOf(args)
        const current = await currentRoutine(http, botId, routineId, args.reviewed)
        const body = writeOf(args, current)
        if (body.trigger === 'call') {
            refuseCalls(readOptions(await call(http, 'GET', botPath(http, botId, '/schedules/options'))), body.trigger)
        }
        return revealOnce(await call(http, 'PUT', botPath(http, botId, `/schedules/${encodeURIComponent(routineId)}`), body))
    }
    if (action === 'disableRoutine') {
        const routineId = routineIdOf(args)
        const current = await currentRoutine(http, botId, routineId, args.reviewed)
        return withoutSecret(
            readRoutine(
                await call(
                    http,
                    'PUT',
                    botPath(http, botId, `/schedules/${encodeURIComponent(routineId)}`),
                    disableWrite(current),
                ),
                false,
            ),
        )
    }
    if (action === 'removeRoutine') {
        const routineId = routineIdOf(args)
        await call(http, 'DELETE', botPath(http, botId, `/schedules/${encodeURIComponent(routineId)}`))
        return undefined
    }
    if (action === 'runRoutine') {
        const routineId = routineIdOf(args)
        return readRunOnce(
            await call(http, 'POST', botPath(http, botId, `/schedules/${encodeURIComponent(routineId)}/run-once`)),
        )
    }
    if (action === 'replaceRoutineSecret') {
        const routineId = routineIdOf(args)
        return revealOnce(
            await call(http, 'POST', botPath(http, botId, `/schedules/${encodeURIComponent(routineId)}/call-secret`)),
        )
    }
    if (action === 'routineDeliveries') {
        const routineId = routineIdOf(args)
        return readDeliveryPage(
            await call(http, 'GET', deliveriesPath(http, botId, routineId, deliveryAfterOf(args))),
        )
    }
    if (action === 'setRoutineAcceptingCalls') {
        requireRoutineConfirmed(args, 'Confirm stopping or resuming calls first.')
        const routineId = routineIdOf(args)
        return withoutSecret(
            readRoutine(
                await call(http, 'PUT', botPath(http, botId, `/schedules/${encodeURIComponent(routineId)}/accepting-calls`), {
                    acceptingCalls: acceptingCallsOf(args),
                }),
                false,
            ),
        )
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

function deliveriesPath(
    http: ScopedHttp,
    botId: string,
    routineId: string,
    after?: RoutineDeliveryCursor,
): string {
    const path = botPath(http, botId, `/schedules/${encodeURIComponent(routineId)}/deliveries`)
    if (!after) return path
    return `${path}?before=${encodeURIComponent(after.receivedAt)}&beforeId=${encodeURIComponent(after.id)}`
}

async function listSpaceRoutines(http: ScopedHttp, after?: string) {
    const query = after ? `?after=${encodeURIComponent(after)}` : ''
    try {
        const page = readPage(await call(http, 'GET', spacePath(http, `/schedules/page${query}`)))
        return { schedules: page.schedules.map(withoutSecret), next: page.next }
    } catch (error) {
        if (!(error instanceof ApiError) || error.status !== 404 || after) throw error
        return {
            schedules: readRoutines(await call(http, 'GET', spacePath(http, '/schedules'))).map(withoutSecret),
            next: null,
        }
    }
}

async function currentRoutine(http: ScopedHttp, botId: string, routineId: string, reviewed: unknown): Promise<BotRoutine> {
    const listed = readRoutines(await call(http, 'GET', botPath(http, botId, '/schedules')))
    const current = listed.find((item) => item.id === routineId)
    if (!current) throw new ApiError(404, 'That routine is gone.')
    if (reviewed && JSON.stringify(reviewed) !== JSON.stringify(withoutSecret(current)))
        throw new ApiError(409, 'The routine changed. Reload it before changing its status.')
    return withoutSecret(current)
}

function revealOnce(value: unknown): BotRoutine {
    return readRoutine(value, true)
}

async function call(http: ScopedHttp, method: string, path: string, body?: unknown): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    try {
        const result = await http.request(method, path, body)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        if (error instanceof TypeError) throw new ApiError(0, error.message)
        throw error
    }
}

function spacePath(http: ScopedHttp, rest: string): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}${rest}`
}

function botPath(http: ScopedHttp, botId: string, rest: string): string {
    return `${spacePath(http, '/bots')}/${encodeURIComponent(botId)}${rest}`
}
