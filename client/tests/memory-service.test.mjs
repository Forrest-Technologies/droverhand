import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import test from 'node:test'
import { readBotDetail, updateRequest } from '../src/botDefinition.ts'
import { memoryLimitsDraft } from '../src/memoryLimitsDraft.ts'
import { readMemoryService, serviceWords } from '../src/memoryService.ts'

const id = '11111111-1111-4111-8111-111111111111'
function detail(memory = {}, more = {}) {
    return {
        id, name: 'Atlas', handle: 'atlas', handleChosen: true, avatar: { emoji: null, fileId: null },
        descriptionForBots: '', instructions: 'Help.', modelConnectionId: id, model: 'sample',
        modelSettings: { temperature: null, maxOutputTokens: null, reasoningEffort: null, webSearch: 'off', structuredOutput: false, fallbacks: null, screenReader: null },
        memorySettings: {
            enabled: true, compaction: 'summarization', compactAtTokens: null, compactAtPercent: null, keepRecentMessages: null,
            maxNoteCharacters: null, maxNotesCharacters: null, ...memory,
        },
        sandboxPolicy: 'none',
        sandboxSettings: { network: 'off', allowedHosts: [], desktop: false, cpus: null, memoryMb: null, diskMb: null, idleMinutes: null },
        sandboxSharedWith: [], status: 'active', parentBotId: null, depth: 0,
        buildLimits: { maxChildren: null, maxDepthBelow: null },
        runLimits: { maxSteps: null, maxTokens: null, maxDelegations: null, maxJudgedChecks: null },
        createdByUserId: null, createdByBotId: null, acceptsBotRequests: true, suggestRules: true, initiativeAllowed: true,
        voice: null, ignoresSpaceInstructions: false, approvalLevel: 'space', simliFaceId: null, talkingAvatarId: null,
        ...more,
    }
}

test('The service switch shows only with a service and memory on', () => {
    const service = { name: 'Sample Recall', working: true }
    assert.equal(serviceWords(service, false), null)
    assert.equal(serviceWords(null, true), null)
    assert.equal(serviceWords(undefined, true), null)
    const words = serviceWords(service, true)
    assert.equal(words.label, 'Learn from conversations with Sample Recall')
    assert.equal(words.about, 'Your messages and this bot’s replies in private conversations are sent to Sample Recall. Deleting a conversation removes it there too.')
    assert.equal(words.silent, '')
})

test('The not answering line shows when the service is not working', () => {
    assert.equal(serviceWords({ name: 'Sample Recall', working: false }, true).silent,
        'Sample Recall isn’t answering right now. This bot still works and still keeps its own notes.')
})

test('A service without models says who chooses them, and one that is not answering says only that', () => {
    const service = { name: 'Sample Recall', working: true, waiting: true }
    assert.equal(serviceWords(service, true).silent,
        'Sample Recall is waiting for models, so it isn’t learning yet. The server owner chooses them in Settings.')
    assert.match(serviceWords({ ...service, working: false }, true).silent, /isn’t answering/)
    assert.deepEqual(readMemoryService(service), service)
    assert.deepEqual(readMemoryService({ name: 'Sample Recall', working: true, waiting: false, leadRecalls: false }),
        { name: 'Sample Recall', working: true })
})

test('A person is told that their lead can recall it, where it can', () => {
    const service = readMemoryService({ name: 'Sample Recall', working: true, leadRecalls: true })
    assert.match(serviceWords(service, true).about,
        / removes it there too\. Your lead bot can recall it too, unless you keep these chats private\.$/)
})

test('The service’s name comes from the server, and an answer without one shows nothing', () => {
    assert.deepEqual(readBotDetail(detail({}, { memoryService: { name: 'Sample Recall', working: false } })).memoryService,
        { name: 'Sample Recall', working: false })
    assert.equal(readBotDetail(detail({}, { memoryService: null })).memoryService, null)
    assert.equal('memoryService' in readBotDetail(detail()), false)
    assert.equal(readMemoryService({ working: true }), null)
})

test('No provider is named in client source', () => {
    const src = new URL('../src/', import.meta.url)
    const named = readdirSync(src, { recursive: true }).filter(file => /\.(ts|tsx)$/.test(file))
        .filter(file => /honcho|mem0/i.test(readFileSync(new URL(file.replaceAll('\\', '/'), src), 'utf8')))
    assert.deepEqual(named, [])
})

test('The switch is saved with the bot’s memory settings, and only when it was changed', () => {
    const saved = readBotDetail(detail({ useMemoryService: true }))
    const draft = fields => memoryLimitsDraft(saved, fields, {})
    const off = draft({ useMemoryService: false })
    assert.deepEqual(off.edits.memorySettings, { useMemoryService: false })
    assert.equal(updateRequest(saved, off.edits).memorySettings.useMemoryService, false)
    assert.equal(updateRequest(saved, off.edits).memorySettings.enabled, true)
    assert.equal(draft({ useMemoryService: true }).edits.memorySettings, undefined, 'the stored value is no change')
    const both = draft({ useMemoryService: false, maxNoteCharacters: '500' }).edits.memorySettings
    assert.deepEqual(both, { maxNoteCharacters: '500', useMemoryService: false })
    // A server that does not say keeps what it stored.
    const silent = readBotDetail(detail())
    const body = updateRequest(silent, memoryLimitsDraft(silent, { maxNoteCharacters: '500' }, {}).edits)
    assert.equal('useMemoryService' in body.memorySettings, false)
})
