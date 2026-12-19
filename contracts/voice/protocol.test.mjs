import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import test from 'node:test'
import {
    assertNoSecretValues,
    avatarSendHeld,
    callQuery,
    clientEndsOversizedInbound,
    encodeText,
    limits,
    pcmByteLength,
    readAvatarFrame,
    runCase,
    serverAcceptsAudio,
    serverAcceptsCommand,
    writeAvatarFrame,
} from './protocol.mjs'

const fixtureDirectory = path.join(import.meta.dirname, 'fixtures')
const required = [
    'connection',
    'authorization',
    'captions',
    'interruption',
    'mute',
    'end',
    'disconnect',
    'audio-only-fallback',
    'avatar-lifecycle',
    'provider-setup',
]

const providerRoutes = [
    'GET /api/spaces/{spaceId}/voice/options',
    'PUT /api/spaces/{spaceId}/voice/settings',
    'GET /api/spaces/{spaceId}/voice/voices',
    'GET /api/spaces/{spaceId}/voice/simli',
    'PUT /api/spaces/{spaceId}/voice/simli/key',
    'DELETE /api/spaces/{spaceId}/voice/simli/key',
    'GET /api/spaces/{spaceId}/voice/simli/faces',
    'GET /api/spaces/{spaceId}/voice/talking-avatar',
    'PUT /api/spaces/{spaceId}/voice/talking-avatar/key',
    'DELETE /api/spaces/{spaceId}/voice/talking-avatar/key',
]

function loadFixtures() {
    return fs.readdirSync(fixtureDirectory)
        .filter(name => name.endsWith('.json'))
        .sort()
        .map(name => JSON.parse(fs.readFileSync(path.join(fixtureDirectory, name), 'utf8')))
}

function assertProvider(fixture) {
    assert.equal(fixture.callSocket.includes('/call'), true)
    const seen = new Set(fixture.routes.map(route => `${route.method} ${route.path}`))
    for (const route of providerRoutes) {
        assert.equal(seen.has(route), true, route)
    }

    for (const route of fixture.routes) {
        assert.equal(route.path.includes('/call'), false)
        if (route.requestFields?.includes('apiKey')) {
            assert.equal(route.echoesSecret, false)
            assert.equal(Object.hasOwn(route.response, 'apiKey'), false)
        }
    }

    assert.equal(fixture.botFace.fields.includes('simliFaceId'), true)
    assert.equal(fixture.botFace.fields.includes('talkingAvatarId'), true)
}

const fixtures = loadFixtures()

test('the voice fixtures cover connection, captions, interruption, mute, end, disconnect and audio-only fallback', () => {
    const ids = fixtures.map(fixture => fixture.id)
    for (const id of required) {
        assert.equal(ids.includes(id), true, id)
    }

    for (const fixture of fixtures) {
        assertNoSecretValues(fixture)
    }
})

for (const fixture of fixtures) {
    if (fixture.kind === 'provider-setup') {
        test(fixture.id, () => assertProvider(fixture))
        continue
    }

    for (const spec of fixture.cases) {
        test(`${fixture.id}: ${spec.name}`, () => {
            runCase({ ...spec, id: fixture.id })
        })
    }
}

test('avatar pictures round-trip and raw audio does not', () => {
    const jpeg = Buffer.from('ffd8ffd9', 'hex')
    assert.equal(jpeg.toString('base64'), '/9j/2Q==')
    const packed = writeAvatarFrame(jpeg, 7, 1420)
    const read = readAvatarFrame(packed)
    assert.equal(read.answer, 7)
    assert.equal(read.audioMs, 1420)
    assert.equal(Buffer.from(read.jpeg).equals(jpeg), true)

    const pcm = Buffer.alloc(960)
    assert.equal(readAvatarFrame(pcm), null)
    assert.equal(readAvatarFrame(packed.subarray(0, packed.length - 1)), null)
    const badFlags = Buffer.from(packed)
    badFlags[8] = 0x80
    assert.equal(readAvatarFrame(badFlags), null)
    assert.equal(pcmByteLength(20), 960)
})

test('text commands use the server property order and omit empty fields', () => {
    assert.equal(
        encodeText({ type: 'ready', model: 'fixture-live', voice: 'fixture-voice', maxMinutes: null }),
        '{"type":"ready","model":"fixture-live","voice":"fixture-voice"}',
    )
    assert.equal(encodeText({ type: 'interrupt', heardMs: 0 }), '{"type":"interrupt","heardMs":0}')
    assert.equal(encodeText({ type: 'hangup' }), '{"type":"hangup"}')
})

test('frame limits and avatar flow control match the server', () => {
    assert.equal(serverAcceptsAudio(limits.maxAudioFrameBytes), true)
    assert.equal(serverAcceptsAudio(limits.maxAudioFrameBytes + 1), false)
    assert.equal(serverAcceptsCommand(limits.maxTextFrameBytes), true)
    assert.equal(serverAcceptsCommand(limits.maxTextFrameBytes + 1), false)
    assert.equal(clientEndsOversizedInbound(limits.maxInboundFrameBytes), false)
    assert.equal(clientEndsOversizedInbound(limits.maxInboundFrameBytes + 1), true)
    assert.equal(avatarSendHeld(3, 0), true)
    assert.equal(avatarSendHeld(2, 0), false)
    assert.equal(callQuery({ avatar: true, narrow: true }), 'avatar=1&video=narrow&vf=bin&va=1')
    assert.equal(callQuery({ avatar: false, narrow: true }), 'vf=bin&va=1')
    assert.equal(limits.sampleRate, 24000)
    assert.equal(limits.avatarStallMs, 4000)
    assert.equal(limits.firstPictureTimeoutMs, 15000)
    assert.equal(limits.faceWaitMs, 1000)
    assert.equal(limits.echoGuardMs, 600)
})
