import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import {
    buildSyntheticAvatarFrame,
    buildSyntheticWav,
    createClientWsParser,
    encodeServerWsFrame,
    generateSyntheticPcmChunks,
} from '../browser/voice.mjs'
import { readAvatarFrame } from '../src/call/frames.ts'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')

function maskClientFrame(opcode, payload, { fin = true, mask = [0x12, 0x34, 0x56, 0x78] } = {}) {
    const bytes = Buffer.from(payload)
    let header
    if (bytes.length < 126) {
        header = Buffer.alloc(2)
        header[0] = (fin ? 0x80 : 0x00) | (opcode & 0x0f)
        header[1] = 0x80 | bytes.length
    } else {
        header = Buffer.alloc(4)
        header[0] = (fin ? 0x80 : 0x00) | (opcode & 0x0f)
        header[1] = 0x80 | 126
        header.writeUInt16BE(bytes.length, 2)
    }
    const maskKey = Buffer.from(mask)
    const masked = Buffer.allocUnsafe(bytes.length)
    for (let i = 0; i < bytes.length; i += 1) masked[i] = bytes[i] ^ maskKey[i & 3]
    return Buffer.concat([header, maskKey, masked])
}

test('the Chromium browser voice proof stays opt-in, out of npm test/check, and adds no dependencies', () => {
    const manifest = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'))
    assert.equal(manifest.scripts.test, 'node --test tests/*.mjs')
    assert.equal(manifest.scripts.check.includes('browser'), false)
    assert.equal(manifest.scripts.check.includes('voice.mjs'), false)
    assert.equal(manifest.dependencies.playwright, undefined)
    assert.equal(manifest.devDependencies.playwright, undefined)
    assert.equal(manifest.dependencies.ws, undefined)
    assert.equal(manifest.devDependencies.ws, undefined)

    const scratch = JSON.parse(fs.readFileSync(path.join(root, 'browser/scratch/package.json'), 'utf8'))
    assert.deepEqual(Object.keys(scratch.dependencies).sort(), ['react', 'react-dom', 'react-native-web'])

    const source = fs.readFileSync(path.join(root, 'browser/voice.mjs'), 'utf8')
    assert.match(source, /buildStaticWeb/)
    assert.match(source, /contentSecurityPolicy/)
    assert.match(source, /chromiumPath/)
    assert.match(source, /loadPlaywright/)
    assert.match(source, /--use-fake-device-for-media-stream/)
    assert.match(source, /--use-file-for-fake-audio-capture=/)
    assert.match(source, /--mute-audio/)
    assert.doesNotMatch(source, /--use-fake-ui-for-media-stream/)
    assert.doesNotMatch(source, /docker|compose\.yaml/i)
    assert.match(source, /127\.0\.0\.1/)
    assert.match(source, /vf=bin&va=1/)
    assert.match(source, /NotAllowedError/)
    assert.match(source, /person_started/)
    assert.match(source, /heardMs/)
    assert.match(source, /avatar_ack/)
    assert.match(source, /hangup/)
    assert.match(source, /securitypolicyviolation/)
    assert.match(source, /about:blank/)
})

test('loopback RFC 6455 parser and encoder handle text, extended binary, fragments, ping, and close', () => {
    const texts = []
    const binaries = []
    const pings = []
    let closes = 0
    const parser = createClientWsParser({
        onText: (text) => texts.push(text),
        onBinary: (bytes) => binaries.push(bytes),
        onPing: (payload) => pings.push(payload),
        onClose: () => {
            closes += 1
        },
    })

    const textFrame = maskClientFrame(0x1, Buffer.from('{"type":"hangup"}', 'utf8'))
    const pcm = Buffer.alloc(960, 0x2a)
    const binFrame = maskClientFrame(0x2, pcm)
    const frag1 = maskClientFrame(0x1, Buffer.from('{"type":', 'utf8'), { fin: false })
    const pingFrame = maskClientFrame(0x9, Buffer.from('hi', 'utf8'))
    const frag2 = maskClientFrame(0x0, Buffer.from('"interrupt"}', 'utf8'), { fin: true })
    const closeFrame = maskClientFrame(0x8, Buffer.alloc(0))

    // Feed in awkward chunk splits to exercise TCP framing boundaries.
    const stream = Buffer.concat([textFrame, binFrame, frag1, pingFrame, frag2, closeFrame])
    parser.push(stream.subarray(0, 7))
    parser.push(stream.subarray(7, 250))
    parser.push(stream.subarray(250))

    assert.deepEqual(texts, ['{"type":"hangup"}', '{"type":"interrupt"}'])
    assert.equal(binaries.length, 1)
    assert.equal(binaries[0].byteLength, 960)
    assert.equal(binaries[0][0], 0x2a)
    assert.equal(pings.length, 1)
    assert.equal(pings[0].toString('utf8'), 'hi')
    assert.equal(closes, 1)

    const shortEncoded = encodeServerWsFrame(0x1, Buffer.from('ok', 'utf8'))
    assert.equal(shortEncoded[0], 0x81)
    assert.equal(shortEncoded[1], 2)
    assert.equal(shortEncoded.subarray(2).toString('utf8'), 'ok')

    const mediumEncoded = encodeServerWsFrame(0x2, Buffer.alloc(1920, 7))
    assert.equal(mediumEncoded[0], 0x82)
    assert.equal(mediumEncoded[1], 126)
    assert.equal(mediumEncoded.readUInt16BE(2), 1920)
    assert.equal(mediumEncoded.length, 4 + 1920)
})

test('synthetic PCM, WAV, and binary avatar fixtures match the voice wire layout', () => {
    const chunks = generateSyntheticPcmChunks({ durationMs: 160, chunkMs: 40, frequencyHz: 440 })
    assert.equal(chunks.length, 4)
    for (const chunk of chunks) assert.equal(chunk.byteLength, 1920)

    const wav = buildSyntheticWav({ durationMs: 100, frequencyHz: 440 })
    assert.equal(wav.subarray(0, 4).toString('ascii'), 'RIFF')
    assert.equal(wav.subarray(8, 12).toString('ascii'), 'WAVE')
    assert.equal(wav.readUInt16LE(22), 1)
    assert.equal(wav.readUInt32LE(24), 24000)
    assert.equal(wav.readUInt16LE(34), 16)
    assert.equal(wav.length, 44 + 4800)

    const avatarBytes = buildSyntheticAvatarFrame({ answer: 3n, audioMs: 240 })
    const parsed = readAvatarFrame(avatarBytes)
    assert.ok(parsed)
    assert.equal(parsed.answer, 3)
    assert.equal(parsed.audioMs, 240)
    assert.deepEqual(Array.from(parsed.jpeg), [0xff, 0xd8, 0xff, 0xd9])
})
