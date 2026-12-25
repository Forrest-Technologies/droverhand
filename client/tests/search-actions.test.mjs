import assert from 'node:assert/strict'
import test from 'node:test'
import { implementedActions } from '../src/actions.ts'
import { handleRecentSearches, recentSearchActions } from '../src/recentSearchHandlers.ts'
import { handleConversation } from '../src/conversationHandlers.ts'

const id = n => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
function http(answer) {
    const calls = []
    return { spaceId: 'space-1', calls, async request(method, path, body) {
        calls.push([method, path, body])
        return { status: 200, value: answer }
    } }
}

test('recent searches use the server addresses and send words only in a body', async () => {
    for (const action of recentSearchActions) assert.ok(implementedActions.includes(action))
    const row = { id: id(1), query: 'river plan', searchedAt: '2026-12-20T10:00:00Z' }
    const list = http([row])
    assert.deepEqual(await handleRecentSearches(list, 'recentSearches'), [{ id: id(1), query: 'river plan' }])
    await handleRecentSearches(list, 'recentSearches', { all: true })
    const one = http(row)
    await handleRecentSearches(one, 'recordSearch', { query: ' river plan ' })
    const gone = http()
    await handleRecentSearches(gone, 'removeRecentSearch', { id: id(1) })
    await handleRecentSearches(gone, 'clearRecentSearches')
    const base = '/api/spaces/space-1/searches/recent'
    assert.deepEqual([...list.calls, ...one.calls, ...gone.calls], [
        ['GET', base + '?limit=9', undefined], ['GET', base + '?limit=1000', undefined], ['POST', base, { query: 'river plan' }],
        ['DELETE', `${base}/${id(1)}`, undefined], ['DELETE', base, undefined],
    ])
    await assert.rejects(handleRecentSearches(gone, 'removeRecentSearch', { id: '../threads' }), /Choose a search/)
    await assert.rejects(handleRecentSearches(http([{ id: 'x' }]), 'recentSearches'), /could not be read/)
})

test('a search sends each filter it has and reads the marks, the origin and the project sections', async () => {
    const hit = {
        messageId: id(2), threadId: id(3), botId: id(4), botName: 'Scout', threadTitle: null, inMainConversation: false,
        fromBot: true, sentAt: '2026-12-20T10:00:00Z', snippet: 'river plan', matches: [{ start: 0, length: 5 }, { start: 9, length: 9 }],
        projectId: null, origin: 'delegation', rootBotId: id(5),
    }
    const older = { sentAt: hit.sentAt, messageId: id(2), rank: 0.25 }
    const server = http({
        hits: [hit], window: 0, indexed: true, older,
        projects: [{ projectId: id(6), name: 'River' }], projectTotal: 12,
        projectFiles: [{ fileId: id(7), projectId: id(6), projectName: 'River', fileName: 'river.pdf', sizeBytes: 2048, uploadedAt: hit.sentAt }],
        projectFileTotal: 1,
        conversationFiles: [{
            fileId: id(8), threadId: id(3), messageId: id(2), botId: id(4), botName: 'Scout',
            fileName: 'river.md', sizeBytes: 12, sharedAt: hit.sentAt, inMainConversation: true,
        }],
        conversationFileTotal: 1,
    })
    const found = await handleConversation(server, 'search', {
        query: 'river', mine: true, bots: [id(4)], project: id(6), since: 'a', until: 'b', from: 'Bot', before: older, more: 'projects', skip: 10,
    })
    assert.deepEqual(server.calls[0][2], {
        query: 'river', mineOnly: true, before: older, botIds: [id(4)], projectId: id(6), since: 'a', until: 'b', from: 'Bot',
        more: 'projects', skip: 10,
    })
    assert.deepEqual(found.hits[0].matches, [{ start: 0, length: 5 }], 'a mark outside the text is dropped')
    assert.equal(found.hits[0].delegated, true)
    assert.equal(found.hits[0].rootBotId, id(5))
    assert.deepEqual(found.older, older)
    assert.deepEqual(found.projects, { rows: [{ projectId: id(6), name: 'River' }], total: 12 })
    assert.equal(found.files.rows[0].sizeBytes, 2048)
    assert.equal(found.chatFiles.rows[0].fileName, 'river.md')
    const none = await handleConversation(http({ hits: [], window: 2000, indexed: false, older: null }), 'search', { query: 'x', bots: [] })
    assert.deepEqual([none.indexed, none.window, none.projects, none.files, none.chatFiles], [false, 2000, undefined, undefined, undefined])
})
