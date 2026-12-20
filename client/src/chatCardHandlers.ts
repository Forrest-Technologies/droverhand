// Shared TypeScript transport for chat.outreach-cards and chat.rule-suggestions:
// DismissOutreach, GiveOutreachFeedback, and AnswerRuleSuggestion.
//
// Each action sends one request bound to the active space with no automatic retries.
// Rule suggestions are never accepted automatically; callers must pass an explicit answer.

import type { ScopedHttp } from './botDefinitionHandlers.ts'
import {
    answerRuleSuggestionBodyOf,
    dismissOutreachBodyOf,
    messageIdOf,
    outreachFeedbackBodyOf,
    readOutreachCard,
    readRuleSuggestion,
    suggestionIdOf,
    threadIdOf,
    type OutreachCard,
    type RuleSuggestion,
} from './chatCards.ts'
import { ApiError } from './http.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const chatCardActions = [
    'dismissOutreach',
    'giveOutreachFeedback',
    'answerRuleSuggestion',
] as const

export type ChatCardAction = (typeof chatCardActions)[number]

const networkFailure = 'Couldn’t connect. Try again.'

export async function handleChatCards(
    http: ScopedHttp,
    action: string,
    args: Record<string, unknown> = {},
): Promise<OutreachCard | RuleSuggestion> {
    if (action === 'dismissOutreach') {
        const threadId = threadIdOf(args)
        const messageId = messageIdOf(args)
        const body = dismissOutreachBodyOf(args)
        return readOutreachCard(
            await call(http, action, 'POST', outreachPath(http, threadId, messageId, '/dismiss'), body),
        )
    }
    if (action === 'giveOutreachFeedback') {
        const threadId = threadIdOf(args)
        const messageId = messageIdOf(args)
        const body = outreachFeedbackBodyOf(args)
        return readOutreachCard(
            await call(http, action, 'PUT', outreachPath(http, threadId, messageId, '/feedback'), body),
        )
    }
    if (action === 'answerRuleSuggestion') {
        const suggestionId = suggestionIdOf(args)
        const body = answerRuleSuggestionBodyOf(args)
        return readRuleSuggestion(
            await call(
                http,
                action,
                'POST',
                spacePath(http, `/rule-suggestions/${encodeURIComponent(suggestionId)}/answer`),
                body,
            ),
            suggestionId,
        )
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function call(
    http: ScopedHttp,
    action: ChatCardAction,
    method: string,
    path: string,
    body: unknown,
): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    try {
        const result = await http.request(method, path, body)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        throw safely(error, action)
    }
}

function safely(error: unknown, action: ChatCardAction): unknown {
    if (!(error instanceof Error)) return error
    if (error instanceof TypeError) return new ApiError(0, networkFailure)
    const status = error instanceof ApiError ? error.status : 0
    if (status === 403 && isGenericRefusal(403, error.message)) {
        return new ApiError(403, forbiddenMessage(action))
    }
    if (status === 404 && isGenericRefusal(404, error.message)) {
        return new ApiError(404, notFoundMessage(action))
    }
    return error
}

function isGenericRefusal(status: number, message: string): boolean {
    const trimmed = message.trim()
    return (
        !trimmed ||
        trimmed === 'Forbidden' ||
        trimmed === 'Not Found' ||
        trimmed === `The server refused the request (${status}).`
    )
}

function forbiddenMessage(action: ChatCardAction): string {
    if (action === 'answerRuleSuggestion') return 'You cannot answer this rule suggestion.'
    if (action === 'giveOutreachFeedback') return 'You cannot send feedback on this outreach message.'
    return 'You cannot dismiss this outreach message.'
}

function notFoundMessage(action: ChatCardAction): string {
    if (action === 'answerRuleSuggestion') return 'That rule suggestion is no longer available.'
    return 'That outreach message is no longer available.'
}

function outreachPath(http: ScopedHttp, threadId: string, messageId: string, rest: string): string {
    return spacePath(
        http,
        `/threads/${encodeURIComponent(threadId)}/messages/${encodeURIComponent(messageId)}/outreach${rest}`,
    )
}

function spacePath(http: ScopedHttp, rest: string): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}${rest}`
}
