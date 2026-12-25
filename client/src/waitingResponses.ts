// Contract v1 answers for a waiting run that asked a person for a secret or for the screen.
// Wire payloads stay in this module. No value here or in any problem message ever repeats
// what the person typed into a secret field.

import type { ActivityToolView, WaitingCallView } from './runDetail'

// The server's sandbox screen and its limits for a typed value and a hand-back note.
const screenWidth = 1024
const screenHeight = 768
const maxSecretUnits = 2000
const controlCharacter = /[\u0000-\u001f\u007f-\u009f]/
const loneSurrogate = /[\ud800-\udfff]/u

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'
const base64Pattern = /^[A-Za-z0-9+/]+={0,2}$/
const unreadableCard = 'The server’s secret request could not be read.'

export class WaitingResponseProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'WaitingResponseProblem'
    }
}

/** What a person sees before a secret is sent. All of it comes from the server. */
export type SecretCardView = {
    call: string
    label: string
    windowTitle: string
    origin?: string
    x: number
    y: number
    submit: boolean
    width: number
    height: number
    /** A PNG data URI of the sandbox screen as it is now. Show it, do not keep it. */
    screenshot: string
}

export type SecretEntry = { value: string; x: number; y: number }

export type HandBack = { done: boolean; note?: string }

export function botIdOf(args: Record<string, unknown>): string {
    return idOf(args.bot, 'Choose a bot first.')
}

export function secretEntryOf(args: Record<string, unknown>): SecretEntry {
    const { value, x, y } = args
    if (
        typeof value !== 'string' ||
        !value ||
        value.length > maxSecretUnits ||
        controlCharacter.test(value) ||
        loneSurrogate.test(value)
    ) {
        throw new WaitingResponseProblem('Enter one line of up to 2,000 characters.')
    }
    if (!isCoordinate(x, screenWidth) || !isCoordinate(y, screenHeight)) {
        throw new WaitingResponseProblem('Choose a point on the sandbox screen.')
    }
    return { value, x, y }
}

export function handBackOf(args: Record<string, unknown>): HandBack {
    if (typeof args.done !== 'boolean') throw new WaitingResponseProblem('Say whether it is done.')
    const answer: HandBack = { done: args.done }
    // The server tells the bot a note only when the person could not do it.
    if (!args.done && typeof args.note === 'string' && args.note.trim()) answer.note = args.note.trim()
    return answer
}

export function readSecretCard(value: unknown, call: string): SecretCardView {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new WaitingResponseProblem(unreadableCard)
    const record = value as Record<string, unknown>
    const { toolCallId, label, windowTitle, origin, submit, screenshot } = record
    const x = numberOf(record.x)
    const y = numberOf(record.y)
    const width = numberOf(record.width)
    const height = numberOf(record.height)
    if (
        typeof toolCallId !== 'string' ||
        toolCallId.toLowerCase() !== call.toLowerCase() ||
        typeof label !== 'string' ||
        !label ||
        typeof windowTitle !== 'string' ||
        !windowTitle ||
        (origin !== null && typeof origin !== 'string') ||
        typeof submit !== 'boolean' ||
        typeof screenshot !== 'string' ||
        !base64Pattern.test(screenshot) ||
        !isCoordinate(x, screenWidth) ||
        !isCoordinate(y, screenHeight) ||
        width === undefined ||
        height === undefined ||
        width < 1 ||
        height < 1
    ) {
        throw new WaitingResponseProblem(unreadableCard)
    }
    const card: SecretCardView = {
        call: toolCallId,
        label,
        windowTitle,
        x,
        y,
        submit,
        width,
        height,
        screenshot: `data:image/png;base64,${screenshot}`,
    }
    if (origin) card.origin = origin
    return card
}

export function idOf(value: unknown, missing: string): string {
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw new WaitingResponseProblem(missing)
    }
    return value
}

function isCoordinate(value: unknown, limit: number): value is number {
    return typeof value === 'number' && Number.isInteger(value) && value >= 0 && value < limit
}

// The contract allows an integer to arrive as a string.
function numberOf(value: unknown): number | undefined {
    const parsed = typeof value === 'string' && value.trim() ? Number(value) : value
    return typeof parsed === 'number' && Number.isInteger(parsed) ? parsed : undefined
}

export function isSecretRequest(name: string) {
    return name === 'computer.ask_secret' || name === 'computer_ask_secret'
}

/** A 204 also covers a refusal after the server claimed the call. Only its own
 * completion event can confirm typing. Never render free text from a result. */
export function typingResult(
    tools: ActivityToolView[],
    call: WaitingCallView,
): 'typed' | 'unconfirmed' | 'unknown' {
    if (!isSecretRequest(call.toolName)) return 'unknown'
    const tool = tools.find((step) => step.toolCallId === call.id && isSecretRequest(step.toolName))
    if (tool?.outcome !== 'completed' || tool.isError || !tool.preview) return 'unknown'
    try {
        const result: unknown = JSON.parse(tool.preview)
        if (result && typeof result === 'object' && 'typed' in result) {
            if (result.typed === true) return 'typed'
            if (result.typed === false) return 'unconfirmed'
        }
    } catch {
        // A missing or truncated preview does not establish the outcome.
    }
    return 'unknown'
}
