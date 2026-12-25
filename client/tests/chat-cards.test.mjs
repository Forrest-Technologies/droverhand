import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createApiTransport, implementedActions } from '../src/actions.ts'
import { ApiError } from '../src/http.ts'
import { memoryStore } from '../src/session.ts'
import {
    ChatCardProblem,
    outreachApprovalStates,
    outreachKinds,
    readOutreachCard,
    readRuleSuggestion,
    readRuleSuggestionNotice,
    ruleSuggestionClosedReasons,
    ruleSuggestionStatuses,
} from '../src/chatCards.ts'
import { chatCardActions, handleChatCards } from '../src/chatCardHandlers.ts'
import { placeSuggestions } from '../src/conversationDecisions.ts'
import { activityOf, applyRunEvent, liveRun, projectHistory, projectMessage, projectThread } from '../src/view.ts'

const ids = {
    space: '11111111-1111-4111-8111-111111111111',
    otherSpace: '22222222-2222-4222-8222-222222222222',
    bot: '33333333-3333-4333-8333-333333333333',
    thread: '44444444-4444-4444-8444-444444444444',
    draftThread: '55555555-5555-4555-8555-555555555555',
    message: '66666666-6666-4666-8666-666666666666',
    otherMessage: '77777777-7777-4777-8777-777777777777',
    suggestion: '88888888-8888-4888-8888-888888888888',
    otherSuggestion: '99999999-9999-4999-8999-999999999999',
    rule: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    toolCall: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
    run: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
    childRun: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
    user: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
}

const scope = { account: 'owner@example.com', space: ids.space }
const outreachBase = `/api/spaces/${ids.space}/threads/${ids.thread}/messages/${ids.message}/outreach`
const suggestionPath = `/api/spaces/${ids.space}/rule-suggestions/${ids.suggestion}/answer`

function wireOutreach(extras = {}) {
    return {
        kind: 'open_loop',
        state: 'sent',
        feedback: null,
        draftThreadId: null,
        approval: null,
        extraIgnored: 'drop-me',
        ...extras,
    }
}

function wireApproval(extras = {}) {
    return {
        toolCallId: ids.toolCall,
        state: 'pending',
        arguments: '{"to":"team@example.com","body":"[redacted]"}',
        extraIgnored: 'drop-me',
        ...extras,
    }
}

function wireSuggestion(extras = {}) {
    return {
        id: ids.suggestion,
        messageId: ids.message,
        botId: ids.bot,
        sentence: 'Always ask me before sending email.',
        whatItDoes: 'Before a tool that changes something. Asks you.',
        status: 'waiting',
        ruleId: null,
        closedReason: null,
        allBots: false,
        extraIgnored: 'drop-me',
        ...extras,
    }
}

function wireMessage(extras = {}) {
    return {
        id: ids.message,
        threadId: ids.thread,
        position: 1,
        role: 'assistant',
        runId: null,
        createdAt: '2026-12-20T01:00:00+00:00',
        steers: false,
        withheld: false,
        scheduleId: null,
        scheduleCron: null,
        runPrincipalUserId: ids.user,
        model: null,
        versions: null,
        edited: false,
        authorUserId: null,
        suggestion: null,
        reactions: [],
        outreach: null,
        steerableRunId: null,
        parts: [{ kind: 'text', text: 'Want me to follow up on the invoice?' }],
        ...extras,
    }
}

function wireThread(extras = {}) {
    return {
        id: ids.thread,
        botId: ids.bot,
        isMain: true,
        isShared: false,
        lastActivityAt: '2026-12-20T01:00:00+00:00',
        ...extras,
    }
}

function jsonResponse(status, value, contentType = 'application/json') {
    const body = value === undefined ? '' : typeof value === 'string' ? value : JSON.stringify(value)
    return {
        ok: status >= 200 && status < 300,
        status,
        type: 'basic',
        headers: new Headers({ 'content-type': contentType }),
        text: async () => body,
    }
}

function streamResponse(chunks) {
    const encoder = new TextEncoder()
    let index = 0
    return {
        ok: true,
        status: 200,
        type: 'basic',
        headers: new Headers({ 'content-type': 'text/event-stream' }),
        text: async () => chunks.join(''),
        body: {
            getReader() {
                return {
                    async read() {
                        if (index >= chunks.length) return { done: true, value: undefined }
                        const value = encoder.encode(chunks[index])
                        index += 1
                        return { done: false, value }
                    },
                    async cancel() {},
                }
            },
            async cancel() {},
        },
    }
}

function sseFrame(seq, type, data, runId = ids.run) {
    const stored = {
        seq,
        runId,
        type,
        data: JSON.stringify(data),
        createdAt: '2026-12-20T01:00:01.000Z',
    }
    return `id: ${seq}\nevent: ${type}\ndata: ${JSON.stringify(stored)}\n\n`
}

async function signedInTransport(handler, options = {}) {
    const calls = []
    const sessionUser = {
        userId: ids.user,
        email: scope.account,
        displayName: 'Owner',
        spaces: [
            { id: ids.space, kind: 'team', name: 'Alpha', slug: 'alpha', role: 'owner' },
            { id: ids.otherSpace, kind: 'team', name: 'Beta', slug: 'beta', role: 'owner' },
        ],
    }
    const request = createApiTransport({
        mode: 'device',
        store: memoryStore(),
        ...options,
        fetch: async (url, init) => {
            const parsed = new URL(url)
            const path = parsed.pathname + parsed.search
            if (path === '/api/antiforgery') {
                return {
                    ok: true,
                    status: 204,
                    type: 'basic',
                    headers: new Headers({ 'set-cookie': 'XSRF-TOKEN=anti; Path=/' }),
                    text: async () => '',
                }
            }
            if (path === '/api/sign-in') {
                return {
                    ok: true,
                    status: 200,
                    type: 'basic',
                    headers: new Headers({
                        'content-type': 'application/json',
                        'set-cookie': 'Session=signed; Path=/',
                    }),
                    text: async () => JSON.stringify(sessionUser),
                }
            }
            if (path === '/api/native/session') {
                return jsonResponse(200, {
                    accessToken: 'access-1',
                    refreshToken: 'refresh-1',
                    expiresIn: 600,
                })
            }
            if (path === '/api/sign-out') {
                return jsonResponse(204, undefined)
            }
            const parsedBody = init.body ? JSON.parse(init.body) : undefined
            calls.push({ method: init.method, path, body: parsedBody, redirect: init.redirect })
            return handler({ method: init.method, path, body: parsedBody, init })
        },
    })
    await request('login', {
        address: 'https://drover.example',
        email: scope.account,
        password: 'correct-horse-battery',
    })
    return { request, calls }
}

test('chat card actions are registered and match OpenAPI v1 contract paths, methods, and schemas', () => {
    assert.deepEqual(chatCardActions, [
        'dismissOutreach',
        'giveOutreachFeedback',
        'answerRuleSuggestion',
    ])
    for (const action of chatCardActions) {
        assert.equal(implementedActions.includes(action), true, action)
    }

    const spec = JSON.parse(
        readFileSync(new URL('../../contracts/openapi/v1.json', import.meta.url), 'utf8'),
    )
    const dismissOp =
        spec.paths['/api/spaces/{spaceId}/threads/{threadId}/messages/{messageId}/outreach/dismiss']?.post
    assert.equal(dismissOp?.operationId, 'DismissOutreach')
    assert.equal(
        dismissOp?.requestBody?.content?.['application/json']?.schema?.$ref,
        '#/components/schemas/OutreachDismissRequest',
    )
    assert.equal(
        dismissOp?.responses?.['200']?.content?.['application/json']?.schema?.$ref,
        '#/components/schemas/OutreachResponse',
    )

    const feedbackOp =
        spec.paths['/api/spaces/{spaceId}/threads/{threadId}/messages/{messageId}/outreach/feedback']?.put
    assert.equal(feedbackOp?.operationId, 'GiveOutreachFeedback')
    assert.equal(
        feedbackOp?.requestBody?.content?.['application/json']?.schema?.$ref,
        '#/components/schemas/OutreachFeedbackRequest',
    )
    assert.equal(
        feedbackOp?.responses?.['200']?.content?.['application/json']?.schema?.$ref,
        '#/components/schemas/OutreachResponse',
    )

    const answerOp = spec.paths['/api/spaces/{spaceId}/rule-suggestions/{suggestionId}/answer']?.post
    assert.equal(answerOp?.operationId, 'AnswerRuleSuggestion')
    assert.equal(
        answerOp?.requestBody?.content?.['application/json']?.schema?.$ref,
        '#/components/schemas/AnswerRuleSuggestionRequest',
    )
    assert.equal(
        answerOp?.responses?.['200']?.content?.['application/json']?.schema?.$ref,
        '#/components/schemas/RuleSuggestionResponse',
    )

    assert.ok(spec.components.schemas.MessageResponse.properties.outreach)
    assert.ok(spec.components.schemas.MessageResponse.properties.suggestion)
})

test('dismissOutreach posts exact v1 payload with default and explicit stopReminding and projects response', async () => {
    const seen = []
    const http = {
        spaceId: ids.space,
        async request(method, path, body) {
            seen.push({ method, path, body })
            if (body.stopReminding) {
                return {
                    status: 200,
                    value: wireOutreach({
                        kind: 'draft_ready',
                        state: 'dismissed',
                        feedback: 'less_of_this',
                        draftThreadId: ids.draftThread,
                        approval: wireApproval({ state: 'denied', arguments: null }),
                    }),
                }
            }
            const omittedApproval = wireOutreach({ state: 'dismissed' })
            delete omittedApproval.approval
            return { status: 200, value: omittedApproval }
        },
    }

    const first = await handleChatCards(http, 'dismissOutreach', {
        thread: ids.thread,
        message: ids.message,
    })
    assert.deepEqual(first, {
        kind: 'open_loop',
        state: 'dismissed',
        feedback: null,
        draftThreadId: null,
        approval: null,
        introduction: null,
        watching: null,
    })

    const second = await handleChatCards(http, 'dismissOutreach', {
        thread: ids.thread,
        message: ids.message,
        stopReminding: true,
    })
    assert.deepEqual(second, {
        kind: 'draft_ready',
        state: 'dismissed',
        feedback: 'less_of_this',
        draftThreadId: ids.draftThread,
        approval: {
            toolCallId: ids.toolCall,
            state: 'denied',
            arguments: null,
        },
        introduction: null,
        watching: null,
    })

    assert.deepEqual(seen, [
        { method: 'POST', path: `${outreachBase}/dismiss`, body: { stopReminding: false } },
        { method: 'POST', path: `${outreachBase}/dismiss`, body: { stopReminding: true } },
    ])
})

test('giveOutreachFeedback sends useful, less_of_this, and null to clear and projects all outreach kinds', async () => {
    const seen = []
    let index = 0
    const http = {
        spaceId: ids.space,
        async request(method, path, body) {
            seen.push({ method, path, body })
            const kind = outreachKinds[index % outreachKinds.length]
            index += 1
            return {
                status: 200,
                value: wireOutreach({
                    kind,
                    state: 'sent',
                    feedback: body.feedback,
                    draftThreadId: kind === 'draft_ready' ? ids.draftThread : null,
                }),
            }
        },
    }

    for (const feedback of ['useful', null, 'less_of_this', 'useful', 'less_of_this', null]) {
        const result = await handleChatCards(http, 'giveOutreachFeedback', {
            thread: ids.thread,
            message: ids.message,
            feedback,
        })
        assert.equal(result.feedback, feedback)
        assert.equal('extraIgnored' in result, false)
    }

    assert.equal(seen.length, 6)
    for (const entry of seen) {
        assert.equal(entry.method, 'PUT')
        assert.equal(entry.path, `${outreachBase}/feedback`)
    }
    assert.deepEqual(
        seen.map((entry) => entry.body),
        [
            { feedback: 'useful' },
            { feedback: null },
            { feedback: 'less_of_this' },
            { feedback: 'useful' },
            { feedback: 'less_of_this' },
            { feedback: null },
        ],
    )
})

test('answerRuleSuggestion sends explicit yes/no and allBots and projects every valid suggestion shape', async () => {
    const seen = []
    const responses = [
        wireSuggestion({ status: 'declined', ruleId: null, closedReason: null, allBots: false }),
        {
            id: ids.suggestion,
            messageId: ids.message,
            botId: ids.bot,
            sentence: 'Always ask me before sending email.',
            whatItDoes: 'Before a tool that changes something. Asks you.',
            status: 'added',
            ruleId: ids.rule,
        },
        wireSuggestion({
            status: 'added',
            ruleId: ids.rule,
            closedReason: null,
            allBots: true,
        }),
    ]
    const http = {
        spaceId: ids.space,
        async request(method, path, body) {
            seen.push({ method, path, body })
            return { status: 200, value: responses.shift() }
        },
    }

    const declined = await handleChatCards(http, 'answerRuleSuggestion', {
        suggestion: ids.suggestion,
        answer: 'no',
    })
    assert.deepEqual(declined, {
        id: ids.suggestion,
        messageId: ids.message,
        botId: ids.bot,
        sentence: 'Always ask me before sending email.',
        whatItDoes: 'Before a tool that changes something. Asks you.',
        status: 'declined',
        ruleId: null,
        closedReason: null,
        allBots: false,
    })

    const addedOneBot = await handleChatCards(http, 'answerRuleSuggestion', {
        suggestion: ids.suggestion,
        answer: 'yes',
    })
    assert.deepEqual(addedOneBot, {
        id: ids.suggestion,
        messageId: ids.message,
        botId: ids.bot,
        sentence: 'Always ask me before sending email.',
        whatItDoes: 'Before a tool that changes something. Asks you.',
        status: 'added',
        ruleId: ids.rule,
        closedReason: null,
        allBots: false,
    })

    const addedAllBots = await handleChatCards(http, 'answerRuleSuggestion', {
        suggestion: ids.suggestion,
        answer: 'yes',
        allBots: true,
    })
    assert.deepEqual(addedAllBots, {
        id: ids.suggestion,
        messageId: ids.message,
        botId: ids.bot,
        sentence: 'Always ask me before sending email.',
        whatItDoes: 'Before a tool that changes something. Asks you.',
        status: 'added',
        ruleId: ids.rule,
        closedReason: null,
        allBots: true,
    })

    assert.deepEqual(seen, [
        { method: 'POST', path: suggestionPath, body: { answer: 'no', allBots: false } },
        { method: 'POST', path: suggestionPath, body: { answer: 'yes', allBots: false } },
        { method: 'POST', path: suggestionPath, body: { answer: 'yes', allBots: true } },
    ])
})

test('input validation rejects missing, coerced, or contradictory args before touching the network', async () => {
    const calls = []
    const http = {
        spaceId: ids.space,
        async request(method, path, body) {
            calls.push({ method, path, body })
            return { status: 200, value: {} }
        },
    }

    const badUuids = [
        undefined,
        null,
        '',
        '   ',
        'not-a-uuid',
        '00000000-0000-0000-0000-000000000000',
        `${ids.thread}/../other`,
        123,
    ]
    for (const bad of badUuids) {
        await assert.rejects(
            handleChatCards(http, 'dismissOutreach', { thread: bad, message: ids.message }),
            ChatCardProblem,
        )
        await assert.rejects(
            handleChatCards(http, 'dismissOutreach', { thread: ids.thread, message: bad }),
            ChatCardProblem,
        )
        await assert.rejects(
            handleChatCards(http, 'giveOutreachFeedback', {
                thread: bad,
                message: ids.message,
                feedback: 'useful',
            }),
            ChatCardProblem,
        )
        await assert.rejects(
            handleChatCards(http, 'giveOutreachFeedback', {
                thread: ids.thread,
                message: bad,
                feedback: 'useful',
            }),
            ChatCardProblem,
        )
        await assert.rejects(
            handleChatCards(http, 'answerRuleSuggestion', { suggestion: bad, answer: 'yes' }),
            ChatCardProblem,
        )
    }

    for (const badStop of [null, 'true', 'false', 1, 0, {}]) {
        await assert.rejects(
            handleChatCards(http, 'dismissOutreach', {
                thread: ids.thread,
                message: ids.message,
                stopReminding: badStop,
            }),
            ChatCardProblem,
        )
    }

    const badFeedback = [
        { thread: ids.thread, message: ids.message },
        { thread: ids.thread, message: ids.message, feedback: undefined },
        { thread: ids.thread, message: ids.message, feedback: '' },
        { thread: ids.thread, message: ids.message, feedback: 'no' },
        { thread: ids.thread, message: ids.message, feedback: 'USEFUL' },
        { thread: ids.thread, message: ids.message, feedback: true },
        { thread: ids.thread, message: ids.message, feedback: 1 },
    ]
    for (const args of badFeedback) {
        await assert.rejects(handleChatCards(http, 'giveOutreachFeedback', args), ChatCardProblem)
    }

    // No automatic acceptance: answer must be explicitly 'yes' or 'no', never defaulted or coerced.
    const badSuggestionArgs = [
        { suggestion: ids.suggestion },
        { suggestion: ids.suggestion, answer: undefined },
        { suggestion: ids.suggestion, answer: null },
        { suggestion: ids.suggestion, answer: true },
        { suggestion: ids.suggestion, answer: false },
        { suggestion: ids.suggestion, answer: '' },
        { suggestion: ids.suggestion, answer: 'YES' },
        { suggestion: ids.suggestion, answer: ' yes ' },
        { suggestion: ids.suggestion, answer: 'accept' },
        { suggestion: ids.suggestion, answer: 'maybe' },
        { suggestion: ids.suggestion, answer: 'no', allBots: true },
        { suggestion: ids.suggestion, answer: 'yes', allBots: 'true' },
        { suggestion: ids.suggestion, answer: 'yes', allBots: 1 },
        { suggestion: ids.suggestion, answer: 'yes', allBots: null },
    ]
    for (const args of badSuggestionArgs) {
        await assert.rejects(handleChatCards(http, 'answerRuleSuggestion', args), ChatCardProblem)
    }

    await assert.rejects(handleChatCards(http, 'unknownChatCardAction', {}), /no HTTP mapping/)
    await assert.rejects(
        handleChatCards({ spaceId: '', request: http.request }, 'dismissOutreach', {
            thread: ids.thread,
            message: ids.message,
        }),
        /Choose a space first/,
    )
    assert.deepEqual(calls, [])
})

test('server refusals preserve specific Problem titles, map generic 403/404, and never retry', async () => {
    const refusalCases = [
        {
            action: 'dismissOutreach',
            args: { ...scope, thread: ids.thread, message: ids.message, stopReminding: true },
            status: 404,
            body: { title: 'Not Found' },
            expectedMessage: 'That outreach message is no longer available.',
        },
        {
            action: 'dismissOutreach',
            args: { ...scope, thread: ids.thread, message: ids.message },
            status: 403,
            body: { title: 'Forbidden' },
            expectedMessage: 'You cannot dismiss this outreach message.',
        },
        {
            action: 'giveOutreachFeedback',
            args: { ...scope, thread: ids.thread, message: ids.message, feedback: 'useful' },
            status: 400,
            body: { title: 'The answer is useful or less_of_this.' },
            expectedMessage: 'The answer is useful or less_of_this.',
        },
        {
            action: 'giveOutreachFeedback',
            args: { ...scope, thread: ids.thread, message: ids.message, feedback: null },
            status: 403,
            body: { title: 'Forbidden' },
            expectedMessage: 'You cannot send feedback on this outreach message.',
        },
        {
            action: 'giveOutreachFeedback',
            args: { ...scope, thread: ids.thread, message: ids.message, feedback: 'less_of_this' },
            status: 404,
            body: { title: 'Not Found' },
            expectedMessage: 'That outreach message is no longer available.',
        },
        {
            action: 'answerRuleSuggestion',
            args: { ...scope, suggestion: ids.suggestion, answer: 'no' },
            status: 404,
            body: { title: 'Not Found' },
            expectedMessage: 'That rule suggestion is no longer available.',
        },
        {
            action: 'answerRuleSuggestion',
            args: { ...scope, suggestion: ids.suggestion, answer: 'yes' },
            status: 403,
            body: { title: 'Forbidden' },
            expectedMessage: 'You cannot answer this rule suggestion.',
        },
        {
            action: 'answerRuleSuggestion',
            args: { ...scope, suggestion: ids.suggestion, answer: 'no' },
            status: 409,
            body: { title: 'This suggestion was already added.' },
            expectedMessage: 'This suggestion was already added.',
        },
        {
            action: 'answerRuleSuggestion',
            args: { ...scope, suggestion: ids.suggestion, answer: 'no' },
            status: 409,
            body: { title: 'This suggestion was already declined.' },
            expectedMessage: 'This suggestion was already declined.',
        },
        {
            action: 'answerRuleSuggestion',
            args: { ...scope, suggestion: ids.suggestion, answer: 'yes' },
            status: 409,
            body: { title: 'The bot is gone, so the rule was not added.' },
            expectedMessage: 'The bot is gone, so the rule was not added.',
        },
        {
            action: 'answerRuleSuggestion',
            args: { ...scope, suggestion: ids.suggestion, answer: 'yes' },
            status: 409,
            body: { title: 'Only an owner or an admin of the space can change what this bot may do.' },
            expectedMessage: 'Only an owner or an admin of the space can change what this bot may do.',
        },
        {
            action: 'answerRuleSuggestion',
            args: { ...scope, suggestion: ids.suggestion, answer: 'yes' },
            status: 409,
            body: {
                title: 'Rules written as a sentence are turned off on this server (deployment rule AllowJudgedRules).',
            },
            expectedMessage:
                'Rules written as a sentence are turned off on this server (deployment rule AllowJudgedRules).',
        },
    ]

    for (const item of refusalCases) {
        const { request, calls } = await signedInTransport(async () =>
            jsonResponse(item.status, item.body, 'application/problem+json'),
        )
        await assert.rejects(request(item.action, item.args), (error) => {
            assert.equal(error instanceof ApiError, true, item.action)
            assert.equal(error.status, item.status, item.action)
            assert.equal(error.message, item.expectedMessage, item.action)
            return true
        })
        assert.equal(calls.length, 1, `no retry for ${item.action} ${item.status}`)
    }

    // Transient / transport failures also never retry automatically.
    const transportActions = [
        ['dismissOutreach', { ...scope, thread: ids.thread, message: ids.message }],
        ['giveOutreachFeedback', { ...scope, thread: ids.thread, message: ids.message, feedback: 'useful' }],
        ['answerRuleSuggestion', { ...scope, suggestion: ids.suggestion, answer: 'yes' }],
    ]

    for (const [action, args] of transportActions) {
        for (const status of [500, 502, 503, 429]) {
            const { request, calls } = await signedInTransport(async () =>
                jsonResponse(status, { title: `Server error ${status}` }, 'application/problem+json'),
            )
            await assert.rejects(request(action, args), (error) => {
                assert.equal(error instanceof ApiError, true)
                assert.equal(error.status, status)
                return true
            })
            assert.equal(calls.length, 1, `no retry on ${status} for ${action}`)
        }

        // Network error
        const network = await signedInTransport(async () => {
            throw new TypeError('Failed to fetch')
        })
        await assert.rejects(network.request(action, args), /Couldn’t connect\. Try again\./)
        assert.equal(network.calls.length, 1, `no retry on network error for ${action}`)

        // Redirect refusal
        const redirect = await signedInTransport(async () => ({
            ok: false,
            status: 302,
            type: 'basic',
            headers: new Headers({ location: 'https://elsewhere.example' }),
            text: async () => '',
        }))
        await assert.rejects(redirect.request(action, args), /redirected/)
        assert.equal(redirect.calls.length, 1, `no retry on redirect for ${action}`)
        assert.equal(redirect.calls[0].redirect, 'manual')

        // Timeout
        const timeout = await signedInTransport(
            async ({ init }) =>
                await new Promise((_resolve, reject) => {
                    init.signal.addEventListener('abort', () => {
                        const err = new Error('aborted')
                        err.name = 'AbortError'
                        reject(err)
                    })
                }),
            { timeoutMs: 20 },
        )
        await assert.rejects(timeout.request(action, args), /ran out of time/)
        assert.equal(timeout.calls.length, 1, `no retry on timeout for ${action}`)
    }
})

test('stale-space requests are rejected before network and never switch the active workspace', async () => {
    const { request, calls } = await signedInTransport(async ({ path }) => {
        if (path === `/api/spaces/${ids.space}/bots`) return jsonResponse(200, [])
        if (path === `${outreachBase}/dismiss`) return jsonResponse(200, wireOutreach({ state: 'dismissed' }))
        return jsonResponse(404, { title: 'Not Found' }, 'application/problem+json')
    })

    // Establish active space = ids.space.
    await request('bots', scope)
    assert.equal(calls.length, 1)

    const staleScope = { account: scope.account, space: ids.otherSpace }
    await assert.rejects(
        request('dismissOutreach', { ...staleScope, thread: ids.thread, message: ids.message }),
        /belongs to another space/,
    )
    await assert.rejects(
        request('giveOutreachFeedback', {
            ...staleScope,
            thread: ids.thread,
            message: ids.message,
            feedback: 'useful',
        }),
        /belongs to another space/,
    )
    await assert.rejects(
        request('answerRuleSuggestion', {
            ...staleScope,
            suggestion: ids.suggestion,
            answer: 'yes',
            allBots: true,
        }),
        /belongs to another space/,
    )

    // None of the stale-space requests reached the network.
    assert.equal(calls.length, 1)

    // Active space is still ids.space.
    const dismissed = await request('dismissOutreach', {
        ...scope,
        thread: ids.thread,
        message: ids.message,
    })
    assert.equal(dismissed.state, 'dismissed')
    assert.equal(calls.length, 2)
    assert.equal(calls[1].path, `${outreachBase}/dismiss`)
})

test('mid-flight session reset or space switch rejects with session-changed error', async () => {
    for (const [action, args, responseBody] of [
        [
            'dismissOutreach',
            { ...scope, thread: ids.thread, message: ids.message },
            wireOutreach({ state: 'dismissed' }),
        ],
        [
            'giveOutreachFeedback',
            { ...scope, thread: ids.thread, message: ids.message, feedback: 'useful' },
            wireOutreach({ feedback: 'useful' }),
        ],
        [
            'answerRuleSuggestion',
            { ...scope, suggestion: ids.suggestion, answer: 'yes' },
            wireSuggestion({ status: 'added', ruleId: ids.rule }),
        ],
    ]) {
        let release
        const gate = new Promise((resolve) => {
            release = resolve
        })
        const { request } = await signedInTransport(async ({ path }) => {
            if (path.endsWith('/bots')) return jsonResponse(200, [])
            await gate
            return jsonResponse(200, responseBody)
        })

        // Start in space A.
        await request('bots', scope)
        const pending = request(action, args)

        // Switch workspace to space B while the chat-card mutation is in flight.
        await request('bots', { account: scope.account, space: ids.otherSpace })
        release()

        await assert.rejects(pending, /The session changed\. Try again\./)
    }

    // Also verify sign-out mid-flight rejects with session-changed error.
    let releaseSignOut
    const signOutGate = new Promise((resolve) => {
        releaseSignOut = resolve
    })
    const { request } = await signedInTransport(async () => {
        await signOutGate
        return jsonResponse(200, wireSuggestion({ status: 'added', ruleId: ids.rule }))
    })
    const pending = request('answerRuleSuggestion', {
        ...scope,
        suggestion: ids.suggestion,
        answer: 'no',
    })
    await request('logout')
    releaseSignOut()
    await assert.rejects(pending, /The session changed\. Try again\./)
})

test('unreadable responses and responses carrying secret-like fields fail closed', async () => {
    const secret = `tok_${crypto.randomUUID().replaceAll('-', '')}`
    const badOutreachCases = [
        null,
        [],
        'sent',
        wireOutreach({ kind: 'unknown_kind' }),
        wireOutreach({ state: 'held' }),
        wireOutreach({ feedback: 'great' }),
        wireOutreach({ draftThreadId: 'not-a-uuid' }),
        wireOutreach({ draftThreadId: '00000000-0000-0000-0000-000000000000' }),
        wireOutreach({ approval: 'pending' }),
        wireOutreach({ approval: wireApproval({ toolCallId: 'not-a-uuid' }) }),
        wireOutreach({ approval: wireApproval({ state: 'waiting' }) }),
        wireOutreach({ approval: wireApproval({ arguments: { raw: true } }) }),
        wireOutreach({ apiKey: secret }),
        wireOutreach({ accessToken: secret }),
        wireOutreach({ approval: wireApproval({ secretValue: secret }) }),
    ]
    for (const payload of badOutreachCases) {
        assert.throws(() => readOutreachCard(payload), (error) => {
            assert.equal(error instanceof ChatCardProblem, true)
            assert.equal(error.message.includes(secret), false)
            return true
        })
    }

    const badSuggestionCases = [
        null,
        [],
        wireSuggestion({ id: 'not-a-uuid' }),
        wireSuggestion({ id: ids.otherSuggestion }),
        wireSuggestion({ messageId: '00000000-0000-0000-0000-000000000000' }),
        wireSuggestion({ botId: 'not-a-uuid' }),
        wireSuggestion({ sentence: '   ' }),
        wireSuggestion({ whatItDoes: '' }),
        wireSuggestion({ status: 'accepted' }),
        wireSuggestion({ ruleId: 'not-a-uuid' }),
        wireSuggestion({ closedReason: 'unknown_reason' }),
        wireSuggestion({ allBots: 'yes' }),
        wireSuggestion({ statement_key: 'a'.repeat(64) }),
        wireSuggestion({ token: secret }),
        wireSuggestion({ password: secret }),
    ]
    for (const payload of badSuggestionCases) {
        assert.throws(() => readRuleSuggestion(payload, ids.suggestion), (error) => {
            assert.equal(error instanceof ChatCardProblem, true)
            assert.equal(error.message.includes(secret), false)
            return true
        })
    }

    // All valid approval states, suggestion statuses, and closedReasons project cleanly.
    for (const approvalState of outreachApprovalStates) {
        const projected = readOutreachCard(
            wireOutreach({
                kind: 'draft_ready',
                draftThreadId: ids.draftThread,
                approval: wireApproval({ state: approvalState }),
            }),
        )
        assert.equal(projected.approval?.state, approvalState)
    }
    for (const status of ruleSuggestionStatuses) {
        const projected = readRuleSuggestion(wireSuggestion({ status }), ids.suggestion)
        assert.equal(projected.status, status)
    }
    for (const closedReason of ruleSuggestionClosedReasons) {
        const projected = readRuleSuggestion(
            wireSuggestion({ status: 'closed', closedReason }),
            ids.suggestion,
        )
        assert.equal(projected.closedReason, closedReason)
    }
})

test('chat projections expose safe outreach and rule suggestion fields on messages without breaking plain messages', () => {
    const plain = projectMessage(wireMessage(), ids.user)
    assert.equal('outreach' in plain, false)
    assert.equal('suggestion' in plain, false)

    const withOutreach = projectMessage(
        wireMessage({
            outreach: wireOutreach({
                kind: 'draft_ready',
                state: 'sent',
                feedback: 'useful',
                draftThreadId: ids.draftThread,
                approval: wireApproval({ state: 'pending' }),
            }),
        }),
        ids.user,
    )
    assert.deepEqual(withOutreach.outreach, {
        kind: 'draft_ready',
        state: 'sent',
        feedback: 'useful',
        draftThreadId: ids.draftThread,
        approval: {
            toolCallId: ids.toolCall,
            state: 'pending',
            arguments: '{"to":"team@example.com","body":"[redacted]"}',
        },
        introduction: null,
        watching: null,
    })
    assert.equal('suggestion' in withOutreach, false)

    const withSuggestion = projectMessage(
        wireMessage({
            role: 'user',
            authorUserId: ids.user,
            parts: [{ kind: 'text', text: 'Always ask me before sending email.' }],
            suggestion: wireSuggestion({ status: 'waiting' }),
        }),
        ids.user,
    )
    assert.deepEqual(withSuggestion.suggestion, {
        id: ids.suggestion,
        messageId: ids.message,
        botId: ids.bot,
        sentence: 'Always ask me before sending email.',
        whatItDoes: 'Before a tool that changes something. Asks you.',
        status: 'waiting',
        ruleId: null,
        closedReason: null,
        allBots: false,
    })
    assert.equal('outreach' in withSuggestion, false)

    // Mismatched suggestion.messageId or secret fields in chat projections fail closed.
    assert.throws(
        () =>
            projectMessage(
                wireMessage({
                    suggestion: wireSuggestion({ messageId: ids.otherMessage }),
                }),
                ids.user,
            ),
        /message could not be read/,
    )
    assert.throws(
        () =>
            projectMessage(
                wireMessage({
                    outreach: wireOutreach({ authorization: 'Bearer leak' }),
                }),
                ids.user,
            ),
        ChatCardProblem,
    )
    assert.throws(
        () =>
            projectMessage(
                wireMessage({
                    suggestion: wireSuggestion({ statement_key: 'a'.repeat(64) }),
                }),
                ids.user,
            ),
        ChatCardProblem,
    )

    // projectHistory preserves both cards in a thread page.
    const history = projectHistory(
        projectThread(wireThread()),
        {
            hasEarlier: false,
            messages: [
                wireMessage({
                    role: 'user',
                    authorUserId: ids.user,
                    suggestion: wireSuggestion({ status: 'waiting' }),
                }),
                wireMessage({
                    id: ids.otherMessage,
                    position: 2,
                    outreach: wireOutreach({ kind: 'morning_brief', state: 'sent' }),
                }),
            ],
        },
        ids.user,
    )
    assert.equal(history.messages[0].suggestion?.id, ids.suggestion)
    assert.equal(history.messages[1].outreach?.kind, 'morning_brief')
})

test('applyRunEvent exposes safe rule.suggested ids without leaking sentences or auto-accepting', async () => {
    const live = liveRun()
    assert.equal('ruleSuggestion' in activityOf(live), false)

    // Malformed, zero-UUID, and secret-bearing payloads are ignored without crashing the stream.
    assert.equal(readRuleSuggestionNotice({ suggestionId: 'bad', messageId: ids.message }), null)
    assert.equal(
        readRuleSuggestionNotice({
            suggestionId: '00000000-0000-0000-0000-000000000000',
            messageId: ids.message,
        }),
        null,
    )
    assert.equal(
        readRuleSuggestionNotice({
            suggestionId: ids.suggestion,
            messageId: ids.message,
            token: 'leak',
        }),
        null,
    )

    assert.equal(
        applyRunEvent(
            live,
            {
                seq: 1,
                runId: ids.run,
                type: 'rule.suggested',
                data: JSON.stringify({ suggestionId: 'not-a-uuid', messageId: ids.message }),
            },
            ids.run,
        ),
        'cursor',
    )
    assert.equal('ruleSuggestion' in activityOf(live), false)

    // Child-run event is ignored.
    assert.equal(
        applyRunEvent(
            live,
            {
                seq: 2,
                runId: ids.childRun,
                type: 'rule.suggested',
                data: JSON.stringify({ suggestionId: ids.suggestion, messageId: ids.message }),
            },
            ids.run,
        ),
        'cursor',
    )
    assert.equal('ruleSuggestion' in activityOf(live), false)

    // Valid root-run event surfaces ONLY suggestionId and messageId (never sentence or extra keys).
    assert.equal(
        applyRunEvent(
            live,
            {
                seq: 3,
                runId: ids.run,
                type: 'rule.suggested',
                data: JSON.stringify({
                    suggestionId: ids.suggestion,
                    messageId: ids.message,
                    sentence: 'Should never be forwarded',
                }),
            },
            ids.run,
        ),
        'view',
    )
    assert.deepEqual(activityOf(live).ruleSuggestion, {
        suggestionId: ids.suggestion,
        messageId: ids.message,
    })

    // Duplicate seq is ignored.
    assert.equal(
        applyRunEvent(
            live,
            {
                seq: 3,
                runId: ids.run,
                type: 'rule.suggested',
                data: JSON.stringify({ suggestionId: ids.otherSuggestion, messageId: ids.otherMessage }),
            },
            ids.run,
        ),
        'duplicate',
    )
    assert.equal(activityOf(live).ruleSuggestion?.suggestionId, ids.suggestion)

    // End-to-end watch + history over createApiTransport: rule.suggested triggers zero answer calls.
    const { request, calls } = await signedInTransport(async ({ path }) => {
        if (path === `/api/spaces/${ids.space}/runs/${ids.run}/events`) {
            return streamResponse([
                sseFrame(1, 'run.started', { status: 'running' }),
                sseFrame(2, 'rule.suggested', {
                    suggestionId: ids.suggestion,
                    messageId: ids.message,
                }),
                sseFrame(3, 'run.completed', { status: 'completed' }),
            ])
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}`) {
            return jsonResponse(200, wireThread())
        }
        if (path === `/api/spaces/${ids.space}/threads/${ids.thread}/messages/page?limit=50`) {
            return jsonResponse(200, {
                hasEarlier: false,
                messages: [
                    wireMessage({
                        role: 'user',
                        authorUserId: ids.user,
                        suggestion: wireSuggestion(),
                    }),
                ],
            })
        }
        return jsonResponse(404, { title: 'Not Found' }, 'application/problem+json')
    })

    const activities = []
    await request(
        'watch',
        { ...scope, run: ids.run, subscription: 1 },
        (event) => {
            if (!('kind' in event)) activities.push(event)
        },
    )
    assert.deepEqual(activities.at(-1)?.ruleSuggestion, {
        suggestionId: ids.suggestion,
        messageId: ids.message,
    })

    const history = await request('history', { ...scope, thread: ids.thread })
    assert.equal(history.messages[0].suggestion?.id, ids.suggestion)

    // Verify no rule-suggestions/.../answer request was ever sent automatically.
    assert.equal(
        calls.some((entry) => entry.path.includes('/rule-suggestions/')),
        false,
    )
})

test('card answers use scoped SendMessage alone and reject a stale session or mismatched response', async () => {
    const answer = { toolCallId: ids.toolCall, choices: [1] }
    const send = { ...scope, thread: ids.thread, answer }
    const gate = Promise.withResolvers()
    const started = Promise.withResolvers()
    const { request, calls } = await signedInTransport(async ({ path, body }) => {
        if (path.endsWith('/bots')) return jsonResponse(200, [])
        assert.equal(path, '/api/spaces/' + ids.space + '/threads/' + ids.thread + '/messages')
        assert.deepEqual(body, { answer })
        if (calls.length === 2) {
            started.resolve()
            await gate.promise
        }
        return jsonResponse(200, {
            message: wireMessage({ role: 'user', authorUserId: ids.user, threadId: ids.draftThread,
                parts: [{ kind: 'answer', answer }] }),
            run: { id: ids.run },
        })
    })
    await request('bots', scope)
    for (const fields of [{ account: 'other@example.test' }, { space: ids.otherSpace }, { thread: '../different' },
        { files: [ids.message] }, { text: 'Unsent' }, { quote: ids.message }, { answer: null }])
        await assert.rejects(request('send', { ...send, ...fields }))
    assert.equal(calls.length, 1)
    const sending = request('send', send)
    await started.promise
    await request('bots', { ...scope, space: ids.otherSpace })
    gate.resolve()
    await assert.rejects(sending, /session changed/i)
    await request('bots', scope)
    await assert.rejects(request('send', send), /Reload/)
    assert.equal(calls.filter(call => call.method === 'POST').length, 2)
})

test('only an eligible approval event offers timed access and exposes device consent', () => {
    const live = liveRun()
    const send = (seq, type, data) => applyRunEvent(live, { seq, type, runId: 'root', data: JSON.stringify(data) }, 'root')
    send(1, 'tool.requested', { toolCallId: 'click', toolName: 'local.click', effect: 'ask' })
    send(2, 'tool.approval_requested', { toolCallId: 'click', canApproveFor15Minutes: true, details: [{ name: 'consent', text: 'Screen access' }] })
    send(3, 'tool.requested', { toolCallId: 'other', toolName: 'local.click', effect: 'ask' })
    send(4, 'tool.approval_requested', { toolCallId: 'other' })
    const [click, other] = activityOf(live).tools
    assert.equal(click.canApproveFor15Minutes, true)
    assert.equal(click.consent, 'Screen access')
    assert.equal(other.canApproveFor15Minutes, undefined)
})

test('placeSuggestions puts rule suggestions below the turn reply or live footer instead of above it', () => {
    const thread = projectThread(wireThread())
    const userMsg = projectMessage(
        wireMessage({
            id: ids.message,
            role: 'user',
            authorUserId: ids.user,
            suggestion: wireSuggestion({ messageId: ids.message }),
        }),
        ids.user,
    )
    const replyMsg = projectMessage(
        wireMessage({ id: ids.otherMessage, role: 'assistant', position: 2 }),
        ids.user,
    )
    const laterUser = projectMessage(
        wireMessage({
            id: '77777777-7777-4777-8777-777777777778',
            role: 'user',
            position: 3,
            authorUserId: ids.user,
        }),
        ids.user,
    )

    // Completed turn: suggestion renders below the bot's reply.
    const completed = placeSuggestions([userMsg, replyMsg], thread, undefined)
    assert.equal(completed.end.length, 0)
    assert.equal(completed.after.get(userMsg.id), undefined)
    assert.equal(completed.after.get(replyMsg.id)?.[0].moved, true)
    assert.equal(completed.after.get(replyMsg.id)?.[0].source.id, userMsg.id)

    // Active run on this turn: suggestion renders in the live footer below the streaming reply.
    const active = placeSuggestions([userMsg], thread, ids.run)
    assert.equal(active.after.size, 0)
    assert.equal(active.end.length, 1)
    assert.equal(active.end[0].source.id, userMsg.id)

    // Earlier turn while a newer turn has an active run: earlier suggestion stays below its own reply.
    const earlier = placeSuggestions([userMsg, replyMsg, laterUser], thread, ids.run)
    assert.equal(earlier.end.length, 0)
    assert.equal(earlier.after.get(replyMsg.id)?.[0].source.id, userMsg.id)

    // Standalone user message with no reply and no active run: stays on the user message.
    const solo = placeSuggestions([userMsg], thread, undefined)
    assert.equal(solo.end.length, 0)
    assert.equal(solo.after.get(userMsg.id)?.[0].moved, false)
})

import { toolGroups } from '../src/messageReading.ts'
import { noteAnswers, noteTitles, reviewInChat } from '../src/chatNotes.ts'
import { decisionOf } from '../src/runDetail.ts'

test('Chat notes keep the exact approval text and the same change on replay and in history', () => {
    const toolCallId = ids.toolCall
    const text = 'Tea. '.repeat(200)
    const before = 'Coffee.'
    const runId = ids.message
    for (const [toolName, action, title] of [
        ['memory.save', 'save', 'Saved to About you'],
        ['memory_change', 'change', 'Changed in About you'],
        ['memory.forget', 'remove', 'Removed from About you'],
    ]) {
        const live = liveRun()
        const send = (seq, type, data) => applyRunEvent(live, { runId, seq, type, data: JSON.stringify({ toolCallId, ...data }) }, runId)
        send(1, 'tool.requested', { toolName })
        const remove = action === 'remove'
        const proposed = { text: remove ? '' : text, before: action === 'save' ? undefined : before }
        send(2, 'tool.approval_requested', { aboutYou: proposed })
        assert.deepEqual(activityOf(live).tools[0].noteApproval, { ...proposed, remove })
        assert.deepEqual(noteAnswers(remove), { yes: remove ? 'Remove' : 'Save', always: 'Always allow',
            no: remove ? 'Keep it' : 'Don’t save' })
        const aboutYou = { action, text: remove ? before : text }
        send(3, 'tool.completed', { outcome: 'completed', isError: false, aboutYou })
        const note = { call: toolCallId, ...aboutYou }
        assert.deepEqual(activityOf(live).tools[0].chatNote, note)
        assert.equal(noteTitles[action], title)
        const page = { messages: [
            { role: 'assistant', parts: [{ kind: 'tool_call', toolCallId, toolName }] },
            { role: 'tool', parts: [{ kind: 'tool_result', toolCallId, result: JSON.stringify({ aboutYou }) }] },
        ].map((m, i) => ({ ...m, runId, id: i ? ids.otherMessage : ids.message, createdAt: new Date(0).toISOString() })) }
        const m = projectHistory({ isYours: true }, page, '').messages[0]
        assert.deepEqual(m.chatNotes, [note])
        assert.deepEqual(m.tools, [])
        assert.equal(reviewInChat({ botId: ids.space, toolName }, ids.space), true)
        assert.equal(reviewInChat({ botId: ids.otherSpace, toolName }, ids.space), false)
        assert.equal(toolGroups([{ ...m, pending: false, tools: ['time_now', 'memory_list'] }]).groups.size, 0)
        assert.equal(projectHistory({}, page, '').messages[0].chatNotes, undefined)
        page.messages[1].parts[0].result = JSON.stringify({ aboutYou: { ...aboutYou, undone: true } })
        const previous = projectHistory({ isYours: true }, page, '').messages[0]
        assert.deepEqual(previous.chatNotes, [{ ...note, undone: true }])
        const failed = structuredClone(page.messages[0])
        failed.parts[0].result = JSON.stringify({ aboutYou })
        assert.deepEqual(projectHistory({ isYours: true }, { messages: [failed] }, '').messages[0].chatNotes, [note])
        page.messages[1].withheld = true
        assert.equal(projectHistory({ isYours: true }, page, '').messages[0].chatNotes, undefined)
    }
    assert.deepEqual(decisionOf({ approve: true, always: true }), { approved: true, always: true })
    assert.deepEqual(decisionOf({ approve: false, always: true }), { approved: false })
})
