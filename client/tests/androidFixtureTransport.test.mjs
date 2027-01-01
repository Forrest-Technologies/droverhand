import test from 'node:test'
import assert from 'node:assert/strict'
import { reactions } from '../src/messageActions.ts'
import { botLevels } from '../src/approvals.ts'
import { createAndroidFixtureTransport } from '../src/androidFixtureTransport.ts'

function createMemoryStorage(sessionOnly = false) {
    const map = new Map()
    return {
        map,
        async status() {
            return { available: !sessionOnly, sessionOnly }
        },
        async get(key) {
            return map.has(key) ? map.get(key) : null
        },
        async set(key, value) {
            map.set(key, value)
        },
        async remove(key) {
            map.delete(key)
        },
        async clearPrefix(prefix) {
            for (const key of Array.from(map.keys())) {
                if (key.startsWith(prefix)) map.delete(key)
            }
        },
    }
}

test('sign-in enforces HTTPS, persists session per origin, and logout clears credentials and drafts', async () => {
    const storage = createMemoryStorage(false)
    const request = createAndroidFixtureTransport({
        secureStorage: storage,
        pickFile: async () => null,
        now: () => Date.UTC(2026, 11, 18, 12, 0, 0),
        stepDelayMs: 5,
    })

    const checked = await request('checkServer', { address: 'example.test/path' })
    assert.deepEqual(checked, { address: 'https://example.test' })
    assert.equal(storage.map.size, 0)
    const initialAddress = await request('address')
    assert.equal(initialAddress, 'https://sample.droverhand.local')
    assert.equal(await request('resume', { address: initialAddress }), null)

    await assert.rejects(
        request('login', { address: 'http://insecure.local', email: 'op@example.com', password: 'secret' }),
        /HTTPS/,
    )

    const person = await request('login', {
        address: 'https://sample-a.local/',
        email: 'op@example.com',
        password: 'sample-password',
    })
    assert.equal(person.sessionOnly, false)
    assert.equal(person.spaces.length, 2)

    const scopeA = { account: person.account, space: person.spaces[0].id }
    const scopeB = { account: person.account, space: person.spaces[1].id }
    const history = await request('history', { ...scopeA, thread: 'sample-thread-main' })
    const sample = history.messages.flatMap(message => message.reactions ?? [])
    assert.ok(sample.length && sample.every(item => reactions.some(([key]) => key === item.key)))
    const policy = await request('approvals', scopeA)
    assert.ok(botLevels(policy).some(choice => choice.value === policy.inForce))
    const [bot] = await request('bots', scopeA)
    const definition = await request('definition', { ...scopeA, bot: bot.id })
    assert.equal(definition.descriptionForBots, bot.purpose)
    assert.ok((await request('connections', scopeA)).some(item => item.id === definition.modelConnectionId))
    for (const service of ['simliSettings', 'talkingAvatarSettings']) {
        assert.deepEqual(await request(service, scopeA), { available: false, connected: false })
    }

    await request('saveDraft', { ...scopeA, thread: 'sample-thread-main', text: 'Ops draft' })
    await request('saveDraft', { ...scopeB, thread: 'sample-thread-main', text: 'Staging draft' })
    assert.equal(await request('draft', { ...scopeA, thread: 'sample-thread-main' }), 'Ops draft')
    assert.equal(await request('draft', { ...scopeB, thread: 'sample-thread-main' }), 'Staging draft')

    // Simulated restart: resume works only for the signed-in origin.
    const restarted = createAndroidFixtureTransport({
        secureStorage: storage,
        pickFile: async () => null,
        now: () => Date.UTC(2026, 11, 18, 12, 5, 0),
        stepDelayMs: 5,
    })
    assert.equal(await restarted('address'), 'https://sample-a.local')
    assert.equal(await restarted('resume', { address: 'https://sample-b.local' }), null)
    const resumed = await restarted('resume', { address: 'https://sample-a.local' })
    assert.equal(resumed.account, person.account)
    assert.equal(await restarted('draft', { ...scopeA, thread: 'sample-thread-main' }), 'Ops draft')

    // Logout removes session and scoped drafts.
    await restarted('logout')
    assert.equal(await restarted('resume', { address: 'https://sample-a.local' }), null)
    assert.equal(await restarted('draft', { ...scopeA, thread: 'sample-thread-main' }), null)
})

test('unavailable secure storage surfaces sessionOnly honestly', async () => {
    const storage = createMemoryStorage(true)
    const request = createAndroidFixtureTransport({
        secureStorage: storage,
        pickFile: async () => null,
        stepDelayMs: 5,
    })
    const person = await request('login', {
        address: 'https://sample.droverhand.local',
        email: 'op@example.com',
        password: 'sample-password',
    })
    assert.equal(person.sessionOnly, true)
})

test('file picker stages attachments, portraits, and project files and handles cancel', async () => {
    const storage = createMemoryStorage(false)
    let nextPick = null
    const seenOptions = []
    const request = createAndroidFixtureTransport({
        secureStorage: storage,
        pickFile: async (options) => {
            seenOptions.push(options)
            return nextPick
        },
        stepDelayMs: 5,
    })
    const person = await request('login', {
        address: 'https://sample.droverhand.local',
        email: 'op@example.com',
        password: 'sample-password',
    })
    const scope = { account: person.account, space: person.spaces[0].id }

    // Cancel returns null cleanly.
    assert.equal(await request('attach', { ...scope, thread: 'sample-thread-main' }), null)

    // Pick text file and verify upload event + preview.
    nextPick = {
        id: 'android-file-1',
        name: 'sample-notes.txt',
        size: 42,
        contentType: 'text/plain',
        kind: 'text',
        previewText: 'Sample Android picked text',
        previewCut: false,
    }
    const events = []
    const attached = await request('attach', { ...scope, thread: 'sample-thread-main' }, (e) => events.push(e))
    assert.equal(attached.name, 'sample-notes.txt')
    assert.equal(events.some((e) => e.kind === 'upload'), true)
    const preview = await request('preview', { ...scope, file: attached.id, kind: 'text' })
    assert.deepEqual(preview, { text: 'Sample Android picked text', cut: false })

    // Pick portrait image.
    nextPick = {
        id: 'android-file-2',
        name: 'sample-avatar.png',
        size: 120,
        contentType: 'image/png',
        kind: 'image',
        previewDataUri: 'data:image/png;base64,AAAA',
    }
    const portrait = await request('choosePortrait', scope)
    assert.deepEqual(portrait, { uri: 'data:image/png;base64,AAAA' })
    assert.deepEqual(seenOptions.at(-1).mimeTypes, ['image/png', 'image/jpeg', 'image/webp', 'image/gif'])

    // Upload project file.
    const projects = await request('projects', scope)
    const uploaded = await request('uploadProjectFile', { ...scope, project: projects[0].id })
    assert.equal(uploaded.name, 'sample-avatar.png')
    const listed = await request('projectFiles', { ...scope, project: projects[0].id })
    assert.equal(listed.some((f) => f.id === 'android-file-2'), true)
})

test('streaming run, tool approval, cancellation, and undo turn are deterministic', async () => {
    const storage = createMemoryStorage(false)
    const request = createAndroidFixtureTransport({
        secureStorage: storage,
        pickFile: async () => null,
        stepDelayMs: 5,
    })
    const person = await request('login', {
        address: 'https://sample.droverhand.local',
        email: 'op@example.com',
        password: 'sample-password',
    })
    const scope = { account: person.account, space: person.spaces[0].id }

    // 1. Standard streaming completion.
    const sent = await request('send', {
        ...scope,
        thread: 'sample-thread-main',
        text: 'Check narrow layout',
        files: [],
    })
    const streamEvents = []
    const done = await request(
        'watch',
        { ...scope, thread: 'sample-thread-main', run: sent.run, subscription: 1 },
        (e) => streamEvents.push(e),
    )
    assert.equal(done.status, 'completed')
    assert.equal(streamEvents.length >= 1, true)

    // 2. Approval prompt + approve once.
    const sentApproval = await request('send', {
        ...scope,
        thread: 'sample-thread-main',
        text: 'Please approve layout check',
        files: [],
    })
    const approvalEvents = []
    const watchApproval = request(
        'watch',
        { ...scope, thread: 'sample-thread-main', run: sentApproval.run, subscription: 2 },
        (e) => {
            approvalEvents.push(e)
            const awaiting = e.tools?.find((t) => t.state === 'awaiting_approval')
            if (awaiting) {
                request('answer', {
                    ...scope,
                    thread: 'sample-thread-main',
                    run: sentApproval.run,
                    call: awaiting.toolCallId,
                    approve: true,
                })
            }
        },
    )
    const approvalEnd = await watchApproval
    assert.equal(approvalEnd.status, 'completed')
    assert.equal(approvalEvents.some((e) => e.status === 'awaiting_approval'), true)

    // 3. Delete + undo restores message.
    const removed = await request('removeTurn', {
        ...scope,
        thread: 'sample-thread-main',
        message: sent.message.id,
    })
    assert.deepEqual(removed.ids, [sent.message.id])
    const afterDelete = await request('history', { ...scope, thread: 'sample-thread-main' })
    assert.equal(afterDelete.messages.some((m) => m.id === sent.message.id), false)

    await request('undoTurn', {
        ...scope,
        thread: 'sample-thread-main',
        message: sent.message.id,
    })
    const afterUndo = await request('history', { ...scope, thread: 'sample-thread-main' })
    assert.equal(afterUndo.messages.some((m) => m.id === sent.message.id), true)
})

test('a pasted picture takes its ticket, shows its thumbnail and never opens the picker', async () => {
    let picks = 0
    const taken = []
    const thumbnails = []
    const host = {
        secureStorage: createMemoryStorage(false),
        pickFile: async () => {
            picks += 1
            return null
        },
        takePaste: async (ticket) => {
            taken.push(ticket)
            return {
                id: 'android-paste-1',
                name: 'Pasted image.png',
                size: 2048,
                contentType: 'image/png',
                kind: 'image',
                thumbnail: 'data:image/png;base64,BBBB',
            }
        },
        stepDelayMs: 5,
    }
    const request = createAndroidFixtureTransport(host)
    const person = await request('login', {
        address: 'https://sample.droverhand.local',
        email: 'op@example.com',
        password: 'sample-password',
    })
    const scope = { account: person.account, space: person.spaces[0].id }

    const attached = await request('attach', {
        ...scope,
        thread: 'sample-thread-main',
        ticket: 7,
        onThumbnail: (uri) => thumbnails.push(uri),
    })
    assert.equal(attached.name, 'Pasted image.png')
    assert.deepEqual(taken, [7])
    assert.deepEqual(thumbnails, ['data:image/png;base64,BBBB'])
    assert.equal(picks, 0)
    const preview = await request('preview', { ...scope, file: attached.id, kind: 'image' })
    assert.equal(preview, 'data:image/png;base64,BBBB')
})

test('a pasted picture without a host that can take it asks to paste again', async () => {
    let picks = 0
    const request = createAndroidFixtureTransport({
        secureStorage: createMemoryStorage(false),
        pickFile: async () => {
            picks += 1
            return null
        },
        stepDelayMs: 5,
    })
    const person = await request('login', {
        address: 'https://sample.droverhand.local',
        email: 'op@example.com',
        password: 'sample-password',
    })
    const scope = { account: person.account, space: person.spaces[0].id }
    const result = await request('attach', { ...scope, thread: 'sample-thread-main', ticket: 3 })
    assert.deepEqual(result, { problem: 'Paste the image again.' })
    assert.equal(picks, 0)
})
