import { record, validId } from './agentCards.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import type { Activity, Request } from './client.ts'
import { ApiError } from './http.ts'
import { callIdOf, threadIdOf } from './runDetail.ts'

export const privateInputActions = [
    'privateInputs', 'privateInput', 'submitPrivateInput', 'declinePrivateInput', 'revokePrivateInput',
] as const

export function requestsInput(name?: string) {
    return name === 'conversation_request_input' || name === 'conversation.request_input'
}

export function latestInputCall(tools: Activity['tools']) {
    for (let i = tools.length - 1; i >= 0; i--) {
        const tool = tools[i]
        if (!tool.helperId && requestsInput(tool.toolName) && (tool.state === 'approved' || tool.state === 'running'))
            return tool.toolCallId
    }
}

export const outcomes = {
    pending: 'Waiting for private input',
    submitted: 'Submitted. Revoke before the action starts.',
    consuming: 'The action has claimed this input. It can no longer be revoked.',
    used: 'Input consumed.',
    declined: 'Request declined.',
    revoked: 'Input revoked.',
    expired: 'Request expired. Ask the bot for a new request.',
    cancelled: 'Request cancelled.',
    unavailable: 'The action failed or input was lost. Ask the bot for a new request.',
    closed: 'Request closed.',
}

type Status = keyof typeof outcomes
export type Receipt = { status: Status; expiresAt: string | null }
export type PrivateCard = Receipt & {
    requestId: string
    runId: string
    botId: string
    reason: string
    operation: string
    destination: string
    confirmation: string
    answer: boolean
    token: boolean
    ttlMinutes: number[]
}

export function openInput(status: Status) {
    return status === 'pending' || status === 'submitted' || status === 'consuming'
}

// An approval can remain in the event history after another request takes over the wait.
export async function currentPrivateInput(request: Request, thread: string, bot: string, run: string,
    call: string | undefined, waiting: boolean, current: () => boolean) {
    async function read(id: string) {
        const card = await request<PrivateCard>('privateInput', { thread, call: id })
        if (card.botId === bot && card.runId === run) return card
    }
    const known = call ? await read(call) : undefined
    if (!waiting || !current() || (known && openInput(known.status))) return known
    const ids = await request<string[]>('privateInputs', { thread })
    for (const id of ids) {
        if (!current()) return
        if (id === call) continue
        const card = await read(id)
        if (card && openInput(card.status)) return card
    }
    return known
}

function check(ok: unknown): asserts ok {
    if (!ok) throw new Error('Couldn’t verify this private request.')
}

function receipt(raw: unknown): Receipt {
    const { status, expiresAt } = record(raw)
    if (typeof status !== 'string' || !Object.hasOwn(outcomes, status)) return { status: 'closed', expiresAt: null }
    const state = status as Status
    if (!openInput(state)) return { status: state, expiresAt: null }
    check(typeof expiresAt === 'string' && Number.isFinite(Date.parse(expiresAt)))
    return { status: state, expiresAt }
}

// Only the authenticated card can define a field. Neither tool arguments nor a chat message can.
export function readPrivateCard(raw: unknown, call: string): PrivateCard {
    const { requestId, runId, botId, reason, operation, destination, confirmation, fields, ttlMinutes } = record(raw)
    check(validId(requestId) && requestId === call && validId(runId) && validId(botId))
    check(typeof reason === 'string' && reason.trim() && [...reason].length <= 400 && !/[\p{Cc}\p{Cf}\p{Cs}]/u.test(reason))
    check(typeof confirmation === 'string' && confirmation.length > 0 && confirmation.length <= 256)
    check(typeof operation === 'string' && typeof destination === 'string')
    check(Array.isArray(ttlMinutes) && ttlMinutes.length > 0 && ttlMinutes.every(n => [1, 5, 15].includes(n))
        && new Set(ttlMinutes).size === ttlMinutes.length)
    const result = receipt(raw)
    let answer = false, token = false
    if (result.status === 'pending') {
        check(Array.isArray(fields) && fields.length > 0 && fields.length <= 2)
        for (const field of fields) {
            const { name, type, sharedWithAgent } = record(field)
            if (name === 'answer') {
                check(!answer && type === 'text' && sharedWithAgent === true)
                answer = true
            } else {
                check(!token && name === 'githubToken' && type === 'secret' && sharedWithAgent === false)
                token = true
            }
        }
        if (token) {
            check(operation === 'Read latest GitHub Actions run' &&
                /^https:\/\/api\.github\.com\/repos\/[A-Za-z0-9-]{1,39}\/(?!\.{1,2}\/)[A-Za-z0-9_.-]{1,100}\/actions\/runs\?per_page=1$/.test(destination))
        } else check(operation === 'Share an answer' && destination === "This conversation's agent")
    }
    return { ...result, requestId, runId, botId, reason, operation, destination, confirmation, answer, token, ttlMinutes }
}

export type PrivateValues = { answer?: string; githubToken?: string }
export function inputProblem(card: PrivateCard, values: PrivateValues, share: boolean) {
    const { answer, githubToken } = values
    if (card.answer && (!answer?.trim() || [...answer].length > 1000 || answer.includes('\0')))
        return 'Enter an answer of up to 1,000 characters.'
    if (card.answer && !share) return 'Choose whether to share your answer before submitting.'
    if (card.token && (!githubToken || !/^[A-Za-z0-9_-]{8,1024}$/.test(githubToken)))
        return 'Enter a token with 8 to 1,024 letters, digits, underscores or hyphens.'
    if (githubToken && answer?.includes(githubToken)) return 'Remove the token from your shared answer.'
    return ''
}

function submission(args: Record<string, unknown>) {
    const { confirmation, ttlMinutes, shareAnswer, answer, githubToken } = args
    check(typeof confirmation === 'string' && confirmation && typeof ttlMinutes === 'number' && [1, 5, 15].includes(ttlMinutes))
    check((answer === undefined && shareAnswer === undefined) || (typeof answer === 'string' && shareAnswer === true))
    check(githubToken === undefined || typeof githubToken === 'string')
    check(answer !== undefined || githubToken !== undefined)
    return { confirmation, ttlMinutes, ...(answer !== undefined && { answer, shareAnswer }), ...(githubToken !== undefined && { githubToken }) }
}

export async function handlePrivateInput(http: ScopedHttp, action: string, args: Record<string, unknown>) {
    check(http.spaceId)
    const base = '/api/spaces/' + encodeURIComponent(http.spaceId) + '/threads/' + threadIdOf(args) + '/private-inputs'
    const call = action === 'privateInputs' ? undefined : callIdOf(args)
    const write = action === 'submitPrivateInput' ? 'submit' : action === 'declinePrivateInput' ? 'decline' :
        action === 'revokePrivateInput' ? 'revoke' : undefined
    check(write || action === 'privateInputs' || action === 'privateInput')
    const path = base + (call ? '/' + call : '') + (write ? '/' + write : '')
    const body = write === 'submit' ? submission(args) : undefined
    try {
        const { status, value } = await http.request(write ? 'POST' : 'GET', path, body)
        if (status !== 200) throw new ApiError(status, '')
        if (write) {
            const result = receipt(value)
            check(result.status === (write === 'submit' ? 'submitted' : write === 'decline' ? 'declined' : 'revoked'))
            return result
        }
        if (call) return readPrivateCard(value, call)
        check(Array.isArray(value) && value.length <= 8 && value.every(validId))
        return value
    } catch (error) {
        // A host or proxy may echo submitted text, even in a conflict response.
        throw new ApiError(error instanceof ApiError ? error.status : 0, 'Couldn’t confirm the private request.')
    }
}
