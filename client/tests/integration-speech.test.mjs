import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import {
    bearerHash,
    exerciseSpeech,
    sampleHeard,
    sampleMarkdown,
    sampleSpeechModelId,
    sampleTranscript,
    sampleVoices,
    startSampleSpeech,
} from '../integration/speech.mjs'

const scope = { account: 'sample.1854@example.test', space: '99999999-9999-4999-8999-999999999999' }
const bot = '33333333-3333-4333-8333-333333333333'
const thread = '55555555-5555-4555-8555-555555555555'
const connection = '66666666-6666-4666-8666-666666666666'
const replyText = 'Sample 1854 reply'

const refusal = (status) => Object.assign(new Error(`refused (${status})`), { status })

// A stand-in for the shared transport and the server behind it, which calls the real sample speech
// service. `fault` breaks one rule the phase has to notice.
function sampleServer(speech, fault = {}) {
    let key = null
    let spaceVoice = null
    let botVoice = null
    let messages = []
    const provider = async (route, init) => {
        const headers = { authorization: `Bearer ${fault.noKey ? 'another' : key}`, ...init.headers }
        return fetch(`${speech.baseUrl}/${route}`, { ...init, headers })
    }
    const slot = () => ({ sources: key ? [{ connectionId: connection, model: sampleSpeechModelId }] : [] })
    const actions = {
        createModelConnection: ({ apiKey }) => {
            key = apiKey
            return { id: connection }
        },
        testModelConnection: () => ({ succeeded: true }),
        fetchCatalog: () => ({ models: [{ model: sampleSpeechModelId }] }),
        setModelVoice: () => ({}),
        voiceOptions: () => ({ listen: slot(), speak: slot(), live: { sources: [] } }),
        listVoices: async () => (await (await provider('audio/voices', {})).json()).voices,
        saveVoiceSettings: ({ edits }) => {
            spaceVoice = edits.speak?.voice ?? null
            return {}
        },
        send: ({ text }) => {
            messages = [
                { id: 'message-own', role: 'user', text },
                { id: 'message-reply', role: 'assistant', text: replyText },
            ]
            return { run: 'run-1', message: messages[0] }
        },
        history: () => ({ messages }),
        setBotVoice: ({ speak }) => {
            botVoice = speak.voice
            return {}
        },
        resetBotVoice: () => {
            botVoice = null
            return {}
        },
        removeModelConnection: () => {
            key = null
        },
        speakText: async ({ messageId, text, voice, format = 'mp3' }) => {
            const message = messages.find((item) => item.id === messageId)
            if (messageId && !message) throw refusal(404)
            if (!key) throw refusal(409)
            const own = message?.role === 'user'
            const input = message ? (own ? (fault.rawMarkdown ? message.text : sampleHeard) : message.text) : text
            const chosen = message ? ((!own && !fault.ignoreBotVoice && botVoice) || spaceVoice) : null
            const response = await provider('audio/speech', {
                method: 'POST',
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({
                    model: sampleSpeechModelId,
                    voice: voice?.trim() || chosen || sampleVoices.first,
                    input,
                    response_format: format,
                }),
            })
            const audio = new Uint8Array(await response.arrayBuffer())
            return {
                format,
                contentType: format === 'wav' ? 'audio/wav' : 'audio/mpeg',
                audio: fault.cutAudio ? audio.subarray(1) : audio,
            }
        },
        transcribeRecording: async ({ audio, contentType }) => {
            if (!key) throw refusal(409)
            const type = contentType.split(';')[0]
            const form = new FormData()
            form.set('model', sampleSpeechModelId)
            form.set('response_format', 'json')
            const sent = fault.wholeBuffer ? new Uint8Array(audio.buffer) : audio
            form.set('file', new Blob([sent], { type }), type === 'audio/wav' ? 'speech.wav' : 'speech.webm')
            const response = await provider('audio/transcriptions', { method: 'POST', body: form })
            const { text } = await response.json()
            return { text: fault.untrimmed ? text : text.trim() }
        },
    }
    return async (action, args) => {
        assert.equal(args.space, scope.space, action)
        assert.ok(actions[action], `unexpected action ${action}`)
        return actions[action](args)
    }
}

async function exercise(fault) {
    const speech = await startSampleSpeech()
    const settled = []
    try {
        await exerciseSpeech({
            request: sampleServer(speech, fault),
            scope,
            bot,
            thread,
            speech,
            settle: async (run) => settled.push(run),
            check: (ok, step) => assert.ok(ok, step),
            refuse: (promise, step, { status }) => assert.rejects(promise, { status }, step),
        })
        return { hits: speech.hits, settled }
    } finally {
        await speech.close()
    }
}

test('the speech phase passes against a server that keeps words, voices and bytes', async () => {
    const { hits, settled } = await exercise()
    assert.deepEqual(settled, ['run-1'])
    assert.equal(hits.filter((hit) => hit.path === '/v1/audio/speech').length, 7)
    assert.equal(hits.filter((hit) => hit.path === '/v1/audio/transcriptions').length, 2)
})

for (const [name, fault, expected] of [
    ['reads the markup aloud', { rawMarkdown: true }, /own message in the space voice: words/],
    ['ignores the bot voice', { ignoreBotVoice: true }, /reply in the bot voice: voice/],
    ['changes the spoken bytes', { cutAudio: true }, /audio bytes/],
    ['sends more than the recording', { wholeBuffer: true }, /recording bytes/],
    ['returns an untrimmed transcript', { untrimmed: true }, /transcript/],
    ['drops the connection key', { noKey: true }, /every audio request carried the key/],
]) {
    test(`the speech phase fails when the server ${name}`, async () => {
        await assert.rejects(exercise(fault), expected)
    })
}

test('the sample speech service listens on loopback and answers from the request alone', async () => {
    const speech = await startSampleSpeech()
    try {
        assert.equal(new URL(speech.baseUrl).hostname, '127.0.0.1')
        const speak = async (voice) => {
            const body = JSON.stringify({ model: sampleSpeechModelId, voice, input: 'Sample', response_format: 'mp3' })
            const response = await fetch(`${speech.baseUrl}/audio/speech`, {
                method: 'POST',
                headers: { authorization: 'Bearer sample-key' },
                body,
            })
            return Buffer.from(await response.arrayBuffer())
        }
        const first = await speak(sampleVoices.first)
        assert.ok(first.equals(await speak(sampleVoices.first)))
        assert.equal(first.equals(await speak(sampleVoices.asked)), false)
        assert.equal(speech.calls('speech')[0].authHash, bearerHash('sample-key'))
        assert.equal(JSON.stringify(speech.hits).includes('sample-key'), false)

        const form = new FormData()
        form.set('model', sampleSpeechModelId)
        form.set('response_format', 'json')
        const audio = new Uint8Array([0, 13, 10, 45, 45, 128, 255])
        form.set('file', new Blob([audio], { type: 'audio/wav' }), 'speech.wav')
        const written = await fetch(`${speech.baseUrl}/audio/transcriptions`, { method: 'POST', body: form })
        assert.equal((await written.json()).text.trim(), sampleTranscript(audio))
        const [call] = speech.calls('transcriptions')
        assert.deepEqual([...call.audio], [...audio])
        assert.equal(call.fileName, 'speech.wav')
        assert.equal(call.contentType, 'audio/wav')

        assert.equal((await fetch(`${speech.baseUrl}/audio/other`)).status, 404)
    } finally {
        await speech.close()
    }
})

test('the smoke reads aloud while signed in, before the export checks, and closes the speech service', () => {
    const read = (name) => fs.readFileSync(new URL(`../integration/${name}`, import.meta.url), 'utf8')
    const smoke = read('run.mjs')
    const call = smoke.indexOf('await exerciseSpeech(')
    assert.ok(call > smoke.indexOf("'marked the main thread seen'"))
    assert.ok(call < smoke.indexOf("request('exportBot'"))
    assert.match(smoke, /owned\.speech\.close\(\)/)
    const phase = read('speech.mjs')
    assert.doesNotMatch(phase, /getUserMedia|MediaRecorder|node:child_process|node:fs|process\.env/)
    const hosts = [...`${phase}${sampleMarkdown}`.matchAll(/https?:\/\/([^/`'")]+)/g)].map((match) => match[1])
    assert.ok(hosts.every((host) => host === '127.0.0.1' || host.startsWith('127.0.0.1:')))
})
