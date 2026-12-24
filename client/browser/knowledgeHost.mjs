// A sample server for the knowledge check. It keeps two bases with sample pages in memory and answers as the
// real routes do: every write is a change with the page before and after it, and an undo is a change too.
import { randomUUID } from 'node:crypto'
import { skillHost } from './skillHost.mjs'

const longTitle = 'Sample findings from the trail survey of the northern ridge, ' +
    'with the notes of every volunteer who walked it in autumn, the state of the four bridges and the list of signs to replace'
const texts = {
    index: ['Sample index', '# Sample index\n\nStart with [the office network](concepts/office-network.md) or [the router](concepts/router-setup.md#reset).\n\n' +
        'Nobody wrote [the backup plan](concepts/backup-plan.md) yet. The maker keeps [a manual](https://example.com/manual.md).\n\n' +
        '<script>window.sampleRan = true</script>\n\n![Sample map](https://example.com/map.png)\n\n[Run this](javascript:window.sampleRan=true)'],
    'concepts/office-network': ['Office network', 'The office has **two routers**. The first one is in the hall, see [Router setup](concepts/router-setup.md).\n\n' +
        '## Addresses\n\n- Sample range for guests\n- Sample range for the desks'],
    'concepts/router-setup': ['Router setup', 'Hold the button for ten sample seconds. The plan is on [the first page](index.md).'],
    'sources/surveys/2026/autumn/north/ridge/volunteers/notes/trail-findings': [longTitle, 'A sample survey with a long title and a deep path.'],
}

/** `answer` may take a request before the sample does, for a failure or a wait. */
export async function knowledgeHost(page, size, answer = () => undefined) {
    const host = await skillHost(page, size, request => answer(request) ?? library.answer(request))
    const library = sampleLibrary(host)
    return Object.assign(host, { library, open: place => page.goto(host.origin + place) })
}

function sampleLibrary({ bot, other, user, thread }) {
    const pages = new Map(), changes = []
    let minute = 0
    const time = () => `2026-12-22T09:${String(minute++ % 60).padStart(2, '0')}:07.123456+00:00`
    const own = { id: randomUUID(), name: null, botId: bot.id, bots: [{ botId: bot.id, canWrite: true }], updatedAt: time() }
    const office = { id: randomUUID(), name: 'Sample office handbook', botId: null, bots: [{ botId: other.id, canWrite: false }], updatedAt: time() }
    const library = {
        own, office, bases: [own, office], changes, answer,
        page: path => [...pages.values()].find(row => row.baseId === own.id && row.path === path),
        /** A change by someone else, as another device or a bot would make it. */
        change: (path, patch, by = { userId: randomUUID() }) => {
            const row = library.page(path)
            return change(row.baseId, 'changed', row.id, { ...row, ...patch }, by)
        },
        remove: path => change(own.id, 'removed', library.page(path).id, undefined, { userId: randomUUID() }),
        fill(count) {
            const first = library.page('index')
            for (let at = 0; at < count; at++) add(own.id, `sample/page-${at}`, `Sample page ${at}`, `Back to [the start](${at % 9 ? 'sample/page-' + (at - at % 9) : 'index'}.md).`)
            return first
        },
    }
    const inBase = base => [...pages.values()].filter(row => row.baseId === base).sort((a, b) => a.path < b.path ? -1 : 1)
    const linksOf = text => [...text.matchAll(/\]\(([^):]+?)\.md(?:#[^)]*)?\)/g)].map(match => match[1])
    const listed = ({ id, path, title, tainted, updatedAt }) => ({ id, path, title, tainted, updatedAt })
    const version = row => row ? { path: row.path, title: row.title, text: row.text, tainted: row.tainted } : null
    function full(row) {
        const rows = inBase(row.baseId)
        return {
            ...listed(row), baseId: row.baseId, text: row.text, source: row.source ?? null, createdAt: row.updatedAt,
            links: linksOf(row.text).map(path => {
                const found = rows.find(other => other.path === path)
                return { path, id: found?.id ?? null, title: found?.title ?? null }
            }),
            linkedFrom: rows.filter(other => linksOf(other.text).includes(row.path)).map(({ id, path, title }) => ({ id, path, title })),
        }
    }
    function change(base, kind, id, after, by, operationId = randomUUID()) {
        const before = pages.get(id)
        if (after) pages.set(id, { ...after, id, baseId: base, updatedAt: time() })
        else pages.delete(id)
        const { path, title } = after ?? before
        const line = { id: randomUUID(), number: changes.length + 1, pageId: id, operationId, kind, path, title,
            userId: null, botId: null, threadId: null, at: time(), ...by }
        changes.unshift({ base, line, before, after: pages.get(id) })
        return { page: after ? full(pages.get(id)) : null, changeId: line.id }
    }
    function add(base, path, title, text, more, by = { botId: bot.id, threadId: thread.id }) {
        return change(base, 'created', randomUUID(), { path, title, text, tainted: false, ...more }, by)
    }
    for (const [path, [title, text]] of Object.entries(texts)) add(own.id, path, title, text, path.endsWith('office-network') && {
        tainted: true, source: { threadId: thread.id, messageId: null, fileId: randomUUID(), fileName: 'sample-network.pdf' },
    })
    add(office.id, 'welcome', 'Sample welcome', 'A sample page of a shared base.')

    const refuse = (status, title) => [{ status, title }, status]
    const counts = base => ({ ...base, pages: inBase(base.id).length, unchecked: inBase(base.id).filter(row => row.tainted).length })
    const mine = { userId: user.userId }
    function answer({ endpoint, method, body, query }) {
        if (endpoint === '/memory-search') return [{ state: 'up_to_date', sentence: 'Search index: up to date.', waiting: 0, connectionId: null, model: null }]
        if (endpoint === '/files/rules') return [{ maxFileBytes: 4096 }]
        if (endpoint === '/knowledge' && method === 'GET') return [{
            bases: library.bases.map(counts), pages: pages.size, maxPages: 2000, maxPageCharacters: 2000,
        }]
        if (endpoint === '/knowledge') {
            if (library.bases.some(base => base.name === body.name)) return refuse(409, 'There is already a knowledge base with this name.')
            const base = { id: randomUUID(), botId: null, updatedAt: time(), ...body }
            library.bases.push(base)
            return [counts(base), 201]
        }
        const owner = /^\/bots\/([^/]+)\/knowledge$/.exec(endpoint)?.[1]
        if (owner) {
            const base = { id: randomUUID(), name: null, botId: owner, bots: [{ botId: owner, canWrite: true }], updatedAt: time() }
            library.bases.push(base)
            return [counts(base)]
        }
        const [, id, part, item, act] = /^\/knowledge\/([^/]+)(?:\/([^/]+))?(?:\/([^/]+))?(?:\/([^/]+))?$/.exec(endpoint) ?? []
        if (!id) return
        const base = library.bases.find(base => base.id === id)
        if (!base) return [{}, 404]
        if (!part) {
            if (method === 'DELETE') {
                library.bases.splice(library.bases.indexOf(base), 1)
                return [null, 204]
            }
            Object.assign(base, body, base.botId && { name: null })
            return [counts(base)]
        }
        const rows = inBase(id)
        if (part === 'pages') {
            const row = pages.get(item)
            if (!item && method === 'GET') return [rows.map(listed)]
            if (item && row?.baseId !== id) return [{}, 404]
            if (method === 'GET') return [full(row)]
            if (method === 'DELETE') return [change(id, 'removed', item, undefined, mine)]
            if (row && body.expectedUpdatedAt !== row.updatedAt) return refuse(409, 'This page has changed since you opened it.')
            if (act === 'approve') return [change(id, 'approved', item, { ...row, tainted: false }, mine)]
            if (!body.title.trim()) return refuse(400, 'Give the page a title.')
            if (body.text.length > 2000)
                return refuse(400, `A page may hold at most 2,000 characters, and this one has ${body.text.length.toLocaleString('en-US')}. Split it into pages that link to each other.`)
            const path = body.path.toLowerCase().replaceAll(' ', '-')
            if (rows.some(other => other.path === path && other !== row)) return refuse(409, 'There is already a page at this path.')
            return [change(id, row ? 'changed' : 'created', row?.id ?? randomUUID(),
                { ...row, path, title: body.title, text: body.text, tainted: false }, mine), row ? 200 : 201]
        }
        if (part === 'changes') {
            const wanted = changes.filter(({ base, line }) => base === id && (!query.has('page') || line.pageId === query.get('page')))
            const found = changes.find(({ line }) => line.id === item)
            if (act === 'undo') {
                const now = pages.get(found.line.pageId)
                if (JSON.stringify(version(now)) === JSON.stringify(version(found.before)))
                    return refuse(409, 'There is nothing to undo. The page is already as it was before.')
                const operation = randomUUID()
                const answers = changes.filter(({ line }) => line.operationId === found.line.operationId)
                    .map(({ line, before }) => change(id, 'undone', line.pageId, before, mine, operation))
                return [answers.at(-1)]
            }
            if (found) return [{ change: found.line, before: version(found.before), after: version(found.after) }]
            const from = query.has('before') ? wanted.filter(({ line }) => line.number < Number(query.get('before'))) : wanted
            return [{ changes: from.slice(0, 50).map(({ line }) => line), older: from.length > 50 ? from[49].line.number : null }]
        }
        if (part === 'search') {
            const words = body.query.toLowerCase().split(/\s+/)
            return [rows.filter(row => words.every(word => (row.title + ' ' + row.text).toLowerCase().includes(word))).map(row => ({
                ...listed(row), snippet: row.text.slice(0, 160), matches: words.flatMap(word => {
                    const start = row.text.slice(0, 160).toLowerCase().indexOf(word)
                    return start < 0 ? [] : [{ start, length: word.length }]
                }),
            }))]
        }
        if (part === 'graph') return [{ pages: rows.map(listed), links: rows.flatMap(row => [...new Set(linksOf(row.text))].map(path => ({
            from: row.id, to: rows.find(other => other.path === path)?.id ?? null, path,
        }))) }]
        if (part === 'export') return { status: 200, contentType: 'application/zip', body: Buffer.from('sample archive') }
        if (part === 'import-file') {
            const files = Buffer.isBuffer(body) ? [
                { path: 'concepts/office-network', title: 'Office network', text: 'A newer sample text.' },
                { path: 'guides/first-week', title: 'Sample first week', text: 'What a new person does first.' },
                { path: 'guides/second-week', title: 'Sample second week', text: 'See [the first week](guides/first-week.md).' },
            ] : body.files.map(({ path, text }) => ({ path: path.replace(/\.md$/i, ''), title: 'Sample ' + path, text }))
            const reviewed = files.map(file => {
                const row = rows.find(row => row.path === file.path)
                return { ...file, cut: file.path.endsWith('first-week'), problem: null,
                    change: !row ? 'new' : row.text === file.text ? 'same' : 'replaces' }
            })
            const digest = JSON.stringify(reviewed.map(row => row.change)).length + '-' + library.bases.length
            if (item === 'review') return [{ reviewed: digest, pages: reviewed, otherFiles: 1, problem: null }]
            const operation = randomUUID()
            const kept = reviewed.filter(row => row.change === 'new' || row.change === 'replaces' && query.get('replace') === 'true')
            const wrote = kept.map(({ path, title, text }) => change(id, 'imported', rows.find(row => row.path === path)?.id ?? randomUUID(),
                { path, title, text, tainted: true }, mine, operation))
            return [{ created: kept.filter(row => row.change === 'new').length, replaced: kept.filter(row => row.change === 'replaces').length,
                leftOut: reviewed.length - kept.length, changeId: wrote[0]?.changeId ?? null }]
        }
    }
    return library
}
