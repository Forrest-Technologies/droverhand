// A sample server for the skill checks: one space, two bots and one conversation. Each check adds its own answers.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { shellFiles } from './build.mjs'
import { contentSecurityPolicy } from './playwright.mjs'

const built = fileURLToPath(new URL('../dist/browser/', import.meta.url))
const origin = 'https://sample.example.test'

/** Runs a check at both widths, dark and light. */
export async function everySize(browser, exercise, out = built) {
    const policy = await contentSecurityPolicy()
    await Promise.all([360, 1280].flatMap(width => ['dark', 'light'].map(async theme => {
        const context = await browser.newContext({
            colorScheme: theme, viewport: { width, height: 800 }, hasTouch: width === 360, reducedMotion: 'reduce',
        })
        try {
            await exercise(await context.newPage(), { width, theme, out, policy })
        } finally {
            await context.close()
        }
    })))
}

/** `answer` returns `[json, status]`, or what `route.fulfill` takes, or nothing for the usual answer. */
export async function skillHost(page, { width, theme, out, policy }, answer) {
    page.setDefaultTimeout(8000)
    // The first load reads the whole client, which a busy computer takes its time over.
    page.setDefaultNavigationTimeout(30_000)
    const space = { id: randomUUID(), role: 'owner', kind: 'team', name: 'Sample team', slug: 'sample' }
    const user = { userId: randomUUID(), email: 'sample@example.test', displayName: 'Sample owner', spaces: [space] }
    const connection = randomUUID()
    const bot = {
        id: randomUUID(), name: 'Sample scout', handle: 'sample-scout', status: 'active', model: 'sample-planner',
        instructions: 'Report trail conditions.', descriptionForBots: 'Checks trail reports', modelConnectionId: connection,
        avatar: { liveFace: false }, modelSettings: { webSearch: 'off' }, memorySettings: { compaction: 'summarization' },
        sandboxPolicy: 'none', sandboxSettings: { network: 'off', allowedHosts: [] }, sandboxSharedWith: [],
        depth: 0, buildLimits: {}, runLimits: { maxSteps: 20 },
    }
    const other = { ...bot, id: randomUUID(), name: 'Sample archivist with a long name', handle: 'sample-archivist' }
    const thread = { id: randomUUID(), botId: bot.id, isMain: true, title: bot.name, lastActivityAt: '2026-12-22T12:00:00Z' }
    const base = '/api/spaces/' + space.id
    const errors = []
    const writes = []
    const messages = []
    page.on('pageerror', error => errors.push(error.message))
    await page.addInitScript(keepStreamsOpen)

    function usual(endpoint) {
        const chat = '/threads/' + thread.id
        if (endpoint === '/bots') return [[bot, other]]
        if (endpoint === '/bots/' + bot.id + '/definition') return [bot]
        if (endpoint === '/threads') return [[thread]]
        if (endpoint === chat) return [thread]
        if (endpoint === chat + '/messages/page') return [{ hasEarlier: false, messages }]
        if (endpoint === chat + '/skill-proposals') return [{ proposals: [] }]
        if (endpoint.endsWith('/dreams')) return [{ dreams: [] }]
        if (endpoint === '/stream' || endpoint.endsWith('/events')) return { contentType: 'text/event-stream', body: ': sample\n\n' }
        if (endpoint === '/voice/options')
            return [{ listen: { sources: [] }, speak: { sources: [] }, live: { sources: [] }, limits: {} }]
        if (endpoint === '/model-connections')
            return [[{ id: connection, name: 'Sample connection', status: 'ready', kind: 'sample', hasKey: false }]]
        if (endpoint === '/approvals') return [{ level: 'ask', inForce: 'ask', locked: false, available: ['ask'] }]
        if (endpoint === '/bot-defaults') return [{ defaults: {
            memoryEnabled: false, memoryChangeable: true, sandboxChangeable: true, limitsChangeable: true,
        } }]
        if (endpoint.endsWith('/limits/options')) return [{ maxSteps: 40 }]
        return [[]]
    }
    await page.route('**/*', async route => {
        const request = route.request()
        const url = new URL(request.url())
        const name = url.pathname
        if (url.origin !== origin) {
            errors.push('Unexpected origin')
            return route.abort()
        }
        if (request.isNavigationRequest() || shellFiles.includes(name.slice(1))) return route.fulfill({
            path: path.join(out, request.isNavigationRequest() ? 'index.html' : name.slice(1)),
            headers: { 'Content-Security-Policy': policy },
        })
        const reply = given => {
            if (!Array.isArray(given)) return route.fulfill(given)
            const [json, status = 200] = given
            return status === 204 ? route.fulfill({ status }) : route.fulfill({ json, status })
        }
        if (name === '/api/antiforgery') return route.fulfill({
            status: 204, headers: { 'Set-Cookie': 'XSRF-TOKEN=' + randomUUID() + '; Path=/; SameSite=Strict' },
        })
        if (name === '/api/session') return reply([user])
        if (name === '/api/setup') return reply([{}, 404])
        if (name === '/api/account/appearance') return reply([{
            themeId: 'front-office', mode: 'system', accent: 'theme', liveness: 'trail-ticker',
        }])
        if (!name.startsWith(base + '/')) return reply([{}, 503])
        const endpoint = name.slice(base.length)
        const method = request.method()
        // An uploaded file is sent as its own bytes.
        const file = /^application\/json/.test(request.headers()['content-type'] ?? '') ? undefined : request.postDataBuffer()
        const body = method === 'GET' || !request.postData() ? undefined : file ?? request.postDataJSON()
        if (method !== 'GET' && !endpoint.endsWith('/seen')) writes.push({ method, endpoint, body })
        const given = await answer({ endpoint, method, body, query: url.searchParams }) ?? usual(endpoint)
        // The page can be gone while an answer was held.
        await reply(given).catch(() => {})
    })

    const narrow = width === 360
    const button = name => page.getByRole('button', { name, exact: typeof name === 'string' })
    const shots = process.env.DROVER_SKILL_SHOTS
    const picture = name => page.screenshot({ path: path.join(shots, `${name}-${width}-${theme}.png`) })
    return {
        origin, space, user, bot, other, thread, messages, writes, errors, narrow, button,
        last: () => writes.at(-1),
        /** Adds to the open stream of a run, or of the space. */
        push: (endpoint, text) => page.evaluate(([name, text]) => window.sampleStreams[name](text), [base + endpoint, text]),
        text: words => page.getByText(words, { exact: true }),
        field: name => page.getByLabel(name, { exact: true }),
        act: name => narrow ? button(name).tap() : button(name).click(),
        key: name => button(name).press('Enter'),
        async capture(state) {
            // An inline link in a sentence is as tall as its line. Every other control is a full target.
            const small = await page.evaluate(() => {
                const wide = document.documentElement.scrollWidth > innerWidth ? ['sideways scroll'] : []
                const controls = '[role=button],[role=option],[role=switch],[role=checkbox],input,textarea'
                return [...wide, ...[...document.querySelectorAll(controls)].filter(node => {
                    const box = node.getBoundingClientRect()
                    return box.width && (box.left < -1 || box.right > innerWidth + 1 || box.height < 44)
                }).map(node => node.getAttribute('aria-label'))]
            })
            assert.deepEqual(small, [], state + ' at ' + width)
            if (shots) await picture(state)
        },
        async failed(error) {
            console.error(width, theme, new URL(page.url()).pathname, errors, (await page.locator('body').innerText()).slice(0, 1200))
            if (shots) await picture('failed')
            throw error
        },
    }
}

// Runs in the page. A stubbed answer ends at once, and the client would say that it is reconnecting.
function keepStreamsOpen() {
    const send = window.fetch
    window.sampleStreams = {}
    window.fetch = async (...given) => {
        const response = await send(...given)
        const name = new URL(response.url || location.href).pathname
        if (!response.ok || !/\/(events|stream)$/.test(name)) return response
        const first = new Uint8Array(await response.arrayBuffer())
        const body = new ReadableStream({ start(stream) {
            stream.enqueue(first)
            window.sampleStreams[name] = text => stream.enqueue(new TextEncoder().encode(text))
        } })
        return Object.defineProperty(response, 'body', { value: body })
    }
}
