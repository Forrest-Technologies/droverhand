// A sample server for the find check and its benchmark: one long conversation, one short one, and a
// record of how many messages each read hands over.
import { randomUUID } from 'node:crypto'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { shellFiles } from './build.mjs'
import { contentSecurityPolicy } from './playwright.mjs'

const built = fileURLToPath(new URL('../dist/browser/', import.meta.url))

/** Runs a check that must end: past its time the process stops, and the browser with it. */
export async function within(seconds, name, run) {
    const limit = setTimeout(() => {
        console.error(name + ' did not end within ' + seconds + ' seconds.')
        process.exit(1)
    }, seconds * 1000)
    try {
        return await run()
    } finally {
        clearTimeout(limit)
    }
}

export function conversationHost(page, out = built, { holdSignals = false } = {}) {
    const origin = 'https://sample.example.test'
    const space = { id: randomUUID(), role: 'owner', kind: 'team', name: 'Sample team', slug: 'sample' }
    const user = { userId: randomUUID(), email: 'sample@example.test', displayName: 'Sample owner', spaces: [space] }
    const bot = { id: randomUUID(), name: 'Sample scout', handle: 'sample-scout', status: 'active', model: 'sample-planner' }
    const other = { ...bot, id: randomUUID(), name: 'Sample harbor desk', handle: 'sample-harbor' }
    const thread = { id: randomUUID(), botId: bot.id, isMain: true, title: bot.name, lastActivityAt: '2026-12-22T12:00:00Z' }
    const second = { ...thread, id: randomUUID(), isMain: false, title: 'Short sample' }
    const base = '/api/spaces/' + space.id
    const short = [{
        id: randomUUID(), threadId: second.id, role: 'user', authorUserId: user.userId, runId: randomUUID(), position: 1,
        createdAt: '2026-12-22T11:00:00Z', parts: [{ kind: 'text', text: 'A short sample chat.' }],
    }]
    const host = {
        origin, user, bot, other, thread, second, rows: [], pageSize: 50, read: [], errors: [],
        open: chat => page.goto(origin + '/chats/' + chat.id),
        /** Serves a whole conversation made elsewhere as one page. */
        adopt(sample) {
            Object.assign(thread, sample.thread)
            bot.id = second.botId = thread.botId
            user.userId = sample.user
            host.rows = sample.rows
            host.pageSize = sample.rows.length
        },
        add(text) {
            const { id: _id, position, ...last } = host.rows.findLast(row => row.role === 'user')
            host.rows.push({ ...last, id: randomUUID(), runId: randomUUID(), position: position + 1000,
                parts: [{ kind: 'text', text }] })
        },
        async start() {
            const policy = await contentSecurityPolicy()
            page.on('pageerror', error => host.errors.push(error.message))
            page.on('console', message => {
                if (message.type() === 'error') host.errors.push(message.text())
            })
            await page.route('**/*', route => answer(route, policy))
            await host.open(thread)
            await page.getByTestId('chat-history').waitFor()
        },
    }

    // Answers as the message page route does: a page starts with a person's message.
    function messages(rows, query) {
        const cursor = query.before ?? query.from ?? query.around
        const at = cursor ? rows.findIndex(row => row.id === cursor) : rows.length
        if (at < 0) return
        let start = query.from ? at : Math.max(0, query.around ? at : at - host.pageSize)
        while (!query.from && start && rows[start].role !== 'user') start--
        const page = rows.slice(start, query.before ? at : undefined)
        host.read.push({ query, count: page.length })
        return { messages: page, hasEarlier: start > 0 }
    }

    async function answer(route, policy) {
        const request = route.request()
        const url = new URL(request.url())
        const name = url.pathname
        const reply = (json, status = 200) => status === 204 ? route.fulfill({ status }) : route.fulfill({ json, status })
        if (url.origin !== origin) {
            host.errors.push('Unexpected origin ' + url.origin)
            return route.abort()
        }
        if (request.isNavigationRequest() || shellFiles.includes(name.slice(1))) return route.fulfill({
            path: path.join(out, request.isNavigationRequest() ? 'index.html' : name.slice(1)),
            headers: { 'Content-Security-Policy': policy },
        })
        if (name === '/api/antiforgery') return route.fulfill({
            status: 204, headers: { 'Set-Cookie': 'XSRF-TOKEN=' + randomUUID() + '; Path=/; SameSite=Strict' },
        })
        if (name === '/api/session') return reply(user)
        if (name === '/api/account/appearance') return reply({
            themeId: 'front-office', mode: 'system', accent: 'theme', liveness: 'trail-ticker',
        })
        const endpoint = name.slice(base.length)
        if (endpoint === '/bots') return reply([bot, other])
        if (endpoint === '/threads') return reply([thread, second])
        for (const chat of [thread, second]) {
            const root = '/threads/' + chat.id
            if (endpoint === root) return reply(chat)
            if (endpoint !== root + '/messages/page') continue
            const found = messages(chat === thread ? host.rows : short, Object.fromEntries(url.searchParams))
            return found ? reply(found) : reply({}, 404)
        }
        if (endpoint === '/threads/search') return reply(search(request.postDataJSON().query))
        if (endpoint === '/searches/recent' && request.method() === 'POST') return reply({
            id: randomUUID(), query: request.postDataJSON().query, searchedAt: '2026-12-22T12:00:00Z' })
        if (endpoint.endsWith('/skill-proposals')) return reply({ proposals: [] })
        if (endpoint.endsWith('/dreams')) return reply({ dreams: [] })
        // A closed signal stream triggers an inbox refresh. Keep a quiet connection
        // pending until the page closes when a check counts its own inbox reads.
        if (endpoint === '/stream' && holdSignals) return
        if (endpoint === '/stream' || endpoint.endsWith('/events')) return route.fulfill({
            contentType: 'text/event-stream', body: ': sample\n\n' })
        if (endpoint === '/voice/options') return reply({
            listen: { sources: [] }, speak: { sources: [] }, live: { sources: [] }, limits: {} })
        return reply([])
    }

    function search(words) {
        const row = host.rows.find(({ parts }) => parts[0].text?.toLowerCase().includes(words.toLowerCase() + ' '))
        return { hits: row ? [{
            messageId: row.id, threadId: thread.id, botId: bot.id, botName: bot.name, threadTitle: thread.title,
            inMainConversation: true, fromBot: false, sentAt: row.createdAt, snippet: row.parts[0].text, matches: [],
            projectId: null, origin: 'interactive', rootBotId: null,
        }] : [], window: 0, older: null, indexed: true }
    }
    return host
}
