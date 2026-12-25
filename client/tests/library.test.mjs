import test from 'node:test'
import assert from 'node:assert/strict'
import { implementedActions } from '../src/actions.ts'
import { handleLibrary, libraryActions } from '../src/libraryHandlers.ts'
import { LibraryProblem, readLibraryPage, readVersions } from '../src/library.ts'
import { readScreen } from '../src/screenRoutes.ts'

const ids = {
    bot: '11111111-1111-4111-8111-111111111111',
    file: '18181818-1818-4181-8181-181818181818',
    thread: '16161616-1616-4161-8161-161616161616',
    message: '17171717-1717-4171-8171-171717171717',
    space: '99999999-9999-4999-8999-999999999999',
}

function entry(overrides = {}) {
    return {
        file: { id: ids.file, name: 'plan.md', contentType: 'text/markdown', kind: 'text', size: 12 },
        versionCount: 3,
        threadId: ids.thread,
        messageId: ids.message,
        inMainConversation: true,
        botId: ids.bot,
        botName: 'Atlas',
        fromBot: true,
        sharedAt: '2026-12-18T12:00:00Z',
        ...overrides,
    }
}

test('the Files screen has its own address', () => {
    assert.deepEqual(readScreen('/files'), { tab: 'Files' })
    assert.equal(readScreen('/files/more'), undefined)
})

test('library projections keep the newest version and drop preview text', () => {
    const page = readLibraryPage({ entries: [entry({ file: { ...entry().file, preview: 'secret' } })], next: 'next' })
    assert.equal(page.entries[0].file.name, 'plan.md')
    assert.equal(page.entries[0].versionCount, 3)
    assert.equal(page.next, 'next')
    assert.equal('preview' in page.entries[0].file, false)
    const versions = readVersions([{ fileId: ids.file, version: 2, size: 12, sha256: 'a'.repeat(64), sharedAt: '2026-12-18T12:00:00Z', messageId: ids.message }])
    assert.equal(versions[0].version, 2)
})

test('handlers list the library and versions on the v1 paths', async () => {
    for (const action of libraryActions) assert.ok(implementedActions.includes(action))
    const calls = []
    const http = {
        spaceId: ids.space,
        async request(method, path) {
            calls.push(`${method} ${path}`)
            if (path.startsWith(`/api/spaces/${ids.space}/files?`) || path === `/api/spaces/${ids.space}/files`)
                return { status: 200, value: { entries: [entry()], next: null } }
            if (path === `/api/spaces/${ids.space}/files/${ids.file}/versions`)
                return { status: 200, value: [{ fileId: ids.file, version: 1, size: 12, sha256: 'a'.repeat(64), sharedAt: '2026-12-18T12:00:00Z', messageId: ids.message }] }
            throw new Error(`unexpected ${method} ${path}`)
        },
    }
    const page = await handleLibrary(http, 'fileLibrary', { q: 'plan', source: 'bot', bot: ids.bot })
    assert.equal(page.entries[0].botName, 'Atlas')
    const versions = await handleLibrary(http, 'fileVersions', { file: ids.file })
    assert.equal(versions[0].version, 1)
    assert.ok(calls[0].includes('q=plan'))
    assert.throws(() => readLibraryPage({}), LibraryProblem)
})
