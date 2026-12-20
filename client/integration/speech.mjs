// Read-aloud and dictation for the #1854 smoke: a synthetic OpenAI-compatible speech service on
// loopback, and the phase that reaches it through the shared transport and the Python server.
// Every voice, byte and transcript here is made up in code. No provider account, microphone or
// speaker is used.
import { createHash, randomBytes } from 'node:crypto'
import http from 'node:http'
import { voiceSettingsOf } from '../src/voiceSettings.ts'

export const sampleSpeechModelId = 'sample-1854-speech'
export const sampleVoices = {
    first: 'sample-1854-voice-first',
    space: 'sample-1854-voice-space',
    bot: 'sample-1854-voice-bot',
    asked: 'sample-1854-voice-asked',
}
export const sampleReadText = 'Sample 1854 voice sample'
export const sampleMarkdown = [
    '# Sample 1854 heading',
    '',
    'Read **this** [sample link](http://127.0.0.1/sample-1854) now.',
    '',
    '```',
    'sample code 1854',
    '```',
].join('\n')
/** `sampleMarkdown` as the server should send it to be spoken. */
export const sampleHeard = 'Sample 1854 heading\n\nRead this sample link now.\n\n(a block of code)'

const missingMessage = '00000000-0000-4000-8000-000000000005'

export async function startSampleSpeech() {
    const hits = []
    const server = http.createServer((req, res) => {
        answer(req, res, hits).catch(() => json(res, 400, { error: { message: 'Invalid sample request.' } }))
    })
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
    const origin = `http://127.0.0.1:${server.address().port}`
    return {
        baseUrl: `${origin}/v1`,
        hits,
        calls: (route) => hits.filter((hit) => hit.path === `/v1/audio/${route}`),
        close: () =>
            new Promise((resolve) => {
                server.closeAllConnections()
                server.close(() => resolve())
            }),
    }
}

/** The transcript the sample service gives for these bytes, so it can only come from them. */
export function sampleTranscript(bytes) {
    return `Sample 1854 heard ${sha256(bytes).slice(0, 16)}`
}

export function bearerHash(key) {
    return sha256(`Bearer ${key}`)
}

async function answer(req, res, hits) {
    const { pathname } = new URL(req.url ?? '/', 'http://127.0.0.1')
    const hit = {
        method: req.method,
        path: pathname,
        authHash: req.headers.authorization ? sha256(req.headers.authorization) : null,
    }
    hits.push(hit)
    const parts = []
    for await (const part of req) parts.push(part)
    const body = Buffer.concat(parts)
    const route = `${req.method} ${pathname}`
    if (route === 'GET /v1/models') {
        json(res, 200, { object: 'list', data: [{ id: sampleSpeechModelId, object: 'model' }] })
    } else if (route === 'GET /v1/audio/voices') {
        json(res, 200, { voices: Object.values(sampleVoices).map((id) => ({ id, name: id })) })
    } else if (route === 'POST /v1/audio/speech') {
        hit.request = JSON.parse(body.toString())
        hit.sent = spoken(hit.request)
        res.writeHead(200, { 'content-type': 'application/octet-stream', 'content-length': hit.sent.length })
        res.end(hit.sent)
    } else if (route === 'POST /v1/audio/transcriptions') {
        const form = await new Response(body, { headers: { 'content-type': req.headers['content-type'] } }).formData()
        const file = form.get('file')
        hit.model = form.get('model')
        hit.responseFormat = form.get('response_format')
        hit.fileName = file.name
        hit.contentType = file.type
        hit.audio = Buffer.from(await file.arrayBuffer())
        // Padded, so the answer shows the server trims what a provider returns.
        json(res, 200, { text: `  ${sampleTranscript(hit.audio)}\n` })
    } else {
        json(res, 404, { error: { message: 'No such sample route.' } })
    }
}

// Not playable audio: a short marker, then bytes that differ for every different request.
function spoken({ model, voice, input, response_format: format }) {
    const digest = createHash('sha256').update(JSON.stringify([model, voice, input, format])).digest()
    return Buffer.concat([Buffer.from(format === 'wav' ? 'RIFF' : 'ID3'), Buffer.from([0, 0x80, 0xff]), digest])
}

export async function exerciseSpeech({ request, scope, bot, thread, speech, settle, check, refuse }) {
    const key = `sample-1854-speech-key-${randomBytes(18).toString('base64url')}`
    const run = (action, args) => request(action, { ...scope, ...args })

    const connection = await run('createModelConnection', {
        name: 'Sample 1854 speech',
        kind: 'openai_compatible',
        baseUrl: speech.baseUrl,
        apiKey: key,
        defaultModel: sampleSpeechModelId,
    })
    const tested = await run('testModelConnection', { connection: connection.id })
    check(tested.succeeded === true, 'speech connection test succeeded', true, tested.succeeded)
    const fetched = await run('fetchCatalog', { connection: connection.id })
    check(fetched.models.some((item) => item.model === sampleSpeechModelId), 'speech catalog model listed', true)
    const source = { connectionId: connection.id, model: sampleSpeechModelId }
    await run('setModelVoice', { ...source, speechToText: true, textToSpeech: true })

    const offered = await run('voiceOptions')
    for (const slot of ['listen', 'speak']) {
        const sources = offered[slot].sources
        check(
            sources.length === 1 && sources[0].connectionId === connection.id && sources[0].model === sampleSpeechModelId,
            `the temporary model is the only ${slot} source`,
            true,
        )
    }
    const listed = await run('listVoices', source)
    check(
        listed.map((voice) => voice.id).join() === Object.values(sampleVoices).join(),
        'speech voices listed from the service',
        Object.values(sampleVoices).join(),
        listed.map((voice) => voice.id).join(),
    )
    check(!JSON.stringify([connection, tested, fetched, offered, listed]).includes(key), 'speech answers hide the key', true)

    // One provider request for each read, carrying these words in this voice, and its exact bytes back.
    const reads = async (args, { input, voice, format = 'mp3' }, step) => {
        const before = speech.calls('speech').length
        const result = await run('speakText', args)
        const sent = speech.calls('speech').slice(before)
        check(sent.length === 1, `${step}: one speech request`, 1, sent.length)
        const [{ request: body, sent: bytes }] = sent
        check(body.model === sampleSpeechModelId, `${step}: model`, sampleSpeechModelId, body.model)
        check(body.input === input, `${step}: words`, JSON.stringify(input), JSON.stringify(body.input))
        check(body.voice === voice, `${step}: voice`, voice, body.voice)
        check(body.response_format === format, `${step}: format asked`, format, body.response_format)
        check(result.format === format, `${step}: format returned`, format, result.format)
        const type = format === 'wav' ? 'audio/wav' : 'audio/mpeg'
        check(result.contentType === type, `${step}: content type`, type, result.contentType)
        check(Buffer.from(result.audio).equals(bytes), `${step}: audio bytes`, bytes.length, result.audio.length)
    }

    await reads(
        { ...source, text: sampleReadText },
        { input: sampleReadText, voice: sampleVoices.first },
        'sample without a voice',
    )
    await reads(
        { ...source, text: sampleReadText, voice: sampleVoices.asked, format: 'wav' },
        { input: sampleReadText, voice: sampleVoices.asked, format: 'wav' },
        'sample with a voice',
    )

    const sent = await run('send', { thread, text: sampleMarkdown })
    await settle(sent.run)
    const history = await run('history', { thread })
    const mine = history.messages.find((message) => message.id === sent.message.id)
    const reply = history.messages.findLast((message) => message.role === 'assistant')
    check(mine?.text === sampleMarkdown, 'stored message keeps its markup', true)
    check(Boolean(reply?.id && reply.text), 'bot reply to read aloud', 'message with text', reply?.text)

    await run('saveVoiceSettings', {
        edits: {
            listen: { ...source, voice: null },
            speak: { ...source, voice: sampleVoices.space },
        },
        previous: voiceSettingsOf(offered),
    })
    await reads(
        { messageId: mine.id },
        { input: sampleHeard, voice: sampleVoices.space },
        'own message in the space voice',
    )
    await run('setBotVoice', { bot, speak: { ...source, voice: sampleVoices.bot } })
    await reads({ messageId: reply.id }, { input: reply.text, voice: sampleVoices.bot }, 'reply in the bot voice')
    await reads(
        { messageId: reply.id, voice: '  ' },
        { input: reply.text, voice: sampleVoices.bot },
        'blank voice keeps the bot voice',
    )
    await reads(
        { messageId: reply.id, voice: sampleVoices.asked },
        { input: reply.text, voice: sampleVoices.asked },
        'asked voice over the bot voice',
    )
    await reads(
        { messageId: mine.id },
        { input: sampleHeard, voice: sampleVoices.space },
        'bot voice leaves the own message in the space voice',
    )

    const writes = async (audio, contentType, { sentType, fileName }) => {
        const before = speech.calls('transcriptions').length
        const result = await run('transcribeRecording', { audio, contentType })
        const calls = speech.calls('transcriptions').slice(before)
        check(calls.length === 1, `${sentType}: one transcription request`, 1, calls.length)
        const [call] = calls
        check(call.model === sampleSpeechModelId, `${sentType}: model`, sampleSpeechModelId, call.model)
        check(call.responseFormat === 'json', `${sentType}: answer asked`, 'json', call.responseFormat)
        check(call.contentType === sentType, `${sentType}: content type`, sentType, call.contentType)
        check(call.fileName === fileName, `${sentType}: file name`, fileName, call.fileName)
        check(call.audio.equals(audio), `${sentType}: recording bytes`, audio.length, call.audio.length)
        const expected = sampleTranscript(audio)
        check(result.text === expected, `${sentType}: transcript`, expected, result.text)
    }
    // Views into a larger buffer, so only the recording itself may be sent.
    const buffer = new Uint8Array(randomBytes(4_096))
    await writes(buffer.subarray(7, 1_031), 'audio/wav', { sentType: 'audio/wav', fileName: 'speech.wav' })
    await writes(buffer.subarray(2_000, 2_512), 'audio/webm;codecs=opus', {
        sentType: 'audio/webm',
        fileName: 'speech.webm',
    })

    const audioHits = speech.hits.filter((hit) => hit.path.startsWith('/v1/audio/'))
    check(audioHits.every((hit) => hit.authHash === bearerHash(key)), 'every audio request carried the key', true)
    const reached = speech.hits.length
    await refuse(run('speakText', { messageId: missingMessage }), 'missing message read refused', { status: 404 })
    check(speech.hits.length === reached, 'missing message reached no provider', reached, speech.hits.length)

    await run('resetBotVoice', { bot, slot: 'speak' })
    const chosen = voiceSettingsOf(await run('voiceOptions'))
    await run('saveVoiceSettings', { edits: { listen: null, speak: null }, previous: chosen })
    await run('removeModelConnection', { connection: connection.id })
    await refuse(run('speakText', { messageId: reply.id }), 'read aloud without a model refused', { status: 409 })
    await refuse(
        run('transcribeRecording', { audio: buffer.subarray(0, 16), contentType: 'audio/wav' }),
        'dictation without a model refused',
        { status: 409 },
    )
    check(speech.hits.length === reached, 'removed connection reached no provider', reached, speech.hits.length)
}

function sha256(value) {
    return createHash('sha256').update(value).digest('hex')
}

function json(res, status, value) {
    res.writeHead(status, { 'content-type': 'application/json' })
    res.end(JSON.stringify(value))
}
