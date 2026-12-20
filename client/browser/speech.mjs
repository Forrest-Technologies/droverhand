// Opt-in repeatable Chromium proof for the browser speech adapters (#413).
// Runs the real src/browserRecorder.ts and src/browserSpeechPlayback.ts, transpiled with the
// installed TypeScript, in a minimal page under the Python server's CSP. Playwright route
// interception answers the loopback origin, so no server listens. Audio is synthetic: Chromium's
// fake capture device only, with output muted. Not part of npm test or npm run check.
import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { client } from './build.mjs'
import { chromiumPath, contentSecurityPolicy, loadPlaywright } from './playwright.mjs'
import { buildSyntheticWav, generateSyntheticPcmChunks } from './voice.mjs'

export const origin = 'http://127.0.0.1:41413'
export const launchArgs = [
    '--use-fake-device-for-media-stream',
    '--mute-audio',
    // Audio needs a person's gesture. Chromium's 'user-gesture-required' value does not enforce
    // that for a headless page; the unprompted-play control fails if this one ever stops doing so.
    '--autoplay-policy=document-user-activation-required',
]

const clipMs = 400
/** Longer than the adapter's one second wait for a suspended context. */
const refusalMs = 2000
const nothingHeld = { openContexts: 0, liveTracks: 0, soundingSources: 0, resetListeners: 0 }

const invoked = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)

if (invoked) {
    const owned = { work: null, browser: null }
    const cleanup = async () => {
        await owned.browser?.close().catch(() => {})
        if (owned.work) await fs.rm(owned.work, { recursive: true, force: true }).catch(() => {})
    }
    for (const signal of ['SIGINT', 'SIGTERM']) {
        process.once(signal, () => void cleanup().finally(() => process.exit(1)))
    }
    try {
        const summary = await runBrowserSpeechProof(owned)
        console.log('Chromium browser speech proof passed:')
        for (const line of summary) console.log(`- ${line}`)
    } catch (error) {
        console.error(error instanceof Error ? error.stack ?? error.message : error)
        process.exitCode = 1
    } finally {
        await cleanup()
    }
}

/** Answers every request the page may make. Anything else returns null and is aborted. */
export async function createResponder(csp) {
    const ts = createRequire(path.join(client, 'package.json'))('typescript')
    const source = path.join(client, 'src')
    const served = new Set()
    const clips = {
        '/clip.wav': ['audio/wav', buildSyntheticWav({ durationMs: clipMs })],
        '/clip.pcm': [
            'audio/pcm',
            Buffer.concat(generateSyntheticPcmChunks({ durationMs: clipMs, chunkMs: clipMs })),
        ],
    }
    const respond = async (url) => {
        const { origin: asked, pathname, search } = new URL(url)
        if (asked !== origin || search) return null
        const reply = (contentType, body, status = 200) => ({
            status,
            headers: { 'content-type': contentType, 'content-security-policy': csp, 'x-content-type-options': 'nosniff' },
            body,
        })
        if (pathname === '/' || pathname === '/away') return reply('text/html; charset=utf-8', pageOf(pathname))
        if (pathname === '/favicon.ico') return reply('image/x-icon', '', 204)
        if (pathname === '/harness.js') return reply('text/javascript', harnessModule())
        if (clips[pathname]) return reply(...clips[pathname])
        if (!pathname.startsWith('/src/') || !pathname.endsWith('.ts')) return null
        const file = path.resolve(client, `.${pathname}`)
        if (!file.startsWith(source + path.sep)) return null
        const text = await fs.readFile(file, 'utf8').catch(() => null)
        if (text === null) return null
        const { outputText } = ts.transpileModule(text, {
            fileName: file,
            compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
        })
        served.add(pathname)
        return reply('text/javascript', outputText)
    }
    return { respond, served }
}

function pageOf(pathname) {
    if (pathname === '/away') return '<!doctype html><meta charset="utf-8"><title>Away</title><p>Away</p>'
    return `<!doctype html>
<meta charset="utf-8">
<title>Speech harness</title>
<button id="record">Record</button>
<button id="play-wav">Play WAV</button>
<button id="play-pcm">Play PCM</button>
<script type="module" src="/harness.js"></script>
`
}

export function harnessModule() {
    return `import { createBrowserRecorder } from '/src/browserRecorder.ts'
import { createBrowserSpeechPlayback } from '/src/browserSpeechPlayback.ts'
(${harness.toString()})(createBrowserRecorder, createBrowserSpeechPlayback)
`
}

// Serialized into the page: it may use only its arguments and browser globals.
function harness(createBrowserRecorder, createBrowserSpeechPlayback) {
    const resets = new Set()
    const session = {
        onReset(listener) {
            resets.add(listener)
            return () => resets.delete(listener)
        },
    }
    // Default hosts throughout: the page's own getUserMedia, MediaRecorder, Web Audio and pagehide.
    const playback = createBrowserSpeechPlayback(session)
    const recorder = createBrowserRecorder(session)

    // Each clip is fetched like a reply would be, so stopping can abort a real request.
    async function clip(kind, signal) {
        const response = await fetch(`/clip.${kind}`, { signal })
        const audio = new Uint8Array(await response.arrayBuffer())
        return { format: kind, contentType: kind === 'pcm' ? 'audio/pcm' : 'audio/wav', audio }
    }
    const outcome = (done) =>
        done.then(
            (value) => ({ value }),
            (error) => ({ error: error.name, message: error.message }),
        )
    const runs = []
    const h = {
        runs,
        recording: null,
        play(kind, load = (signal) => clip(kind, signal), from = playback) {
            const run = from.play(load)
            const entry = { outcome: null, result: outcome(run.done), signal: null }
            void entry.result.then((value) => (entry.outcome = value))
            runs.push(entry)
            return entry
        },
        /** A load that never answers, to replace or reset a run before it is audible. */
        playPending() {
            let signal
            const entry = h.play('wav', (given) => {
                signal = given
                return new Promise(() => {})
            })
            entry.signal = signal
        },
        playFromSecondInstance(kind) {
            h.play(kind, undefined, createBrowserSpeechPlayback(session))
        },
        reset() {
            for (const listener of [...resets]) listener()
        },
        resetListeners: () => resets.size,
        record() {
            h.recording = recorder.start().then((live) => (h.live = live))
            h.started = outcome(h.recording.then(() => 'recording'))
        },
        async finishRecording() {
            const { audio, contentType, limitReached } = await h.live.stop()
            const decoder = new OfflineAudioContext(1, 1, 48000)
            const decoded = await decoder.decodeAudioData(new Uint8Array(audio).buffer)
            const peak = decoded.getChannelData(0).reduce((most, sample) => Math.max(most, Math.abs(sample)), 0)
            return { bytes: audio.byteLength, contentType, limitReached, duration: decoded.duration, peak }
        },
        async cancelRecording() {
            const done = outcome(h.live.done)
            recorder.cancel()
            return done
        },
        async resetRecording() {
            const done = outcome(h.live.done)
            h.reset()
            return done
        },
        async resetWhileStarting() {
            const started = outcome(recorder.start())
            h.reset()
            return started
        },
        stopRecording() {
            h.stopped = outcome(h.live.stop().then(() => 'audio'))
        },
        async cancelWhileStarting() {
            const started = outcome(recorder.start())
            recorder.cancel()
            return started
        },
        async disposed() {
            recorder.dispose()
            return { available: recorder.available(), ...(await outcome(recorder.start())) }
        },
    }
    window.harness = h
    const press = (id, work) => document.getElementById(id).addEventListener('click', work)
    press('record', () => h.record())
    press('play-wav', () => h.play('wav'))
    press('play-pcm', () => h.play('pcm'))
    // Negative control: nobody has touched this page, so the browser must refuse to play.
    if (location.hash === '#unprompted') h.play('pcm')
    document.body.dataset.ready = 'true'
}

// Runs before the page's own scripts. Wraps the platform to observe it. It changes nothing unless
// a scenario asks it to hold recorded audio back from being read.
function observePlatform() {
    const seen = { contexts: [], sources: [], tracks: [], asked: 0, violations: [] }
    window.seen = seen
    document.addEventListener('securitypolicyviolation', (event) => seen.violations.push(event.violatedDirective))
    const Context = window.AudioContext
    window.AudioContext = class extends Context {
        constructor(...args) {
            super(...args)
            seen.contexts.push({ context: this, inGesture: navigator.userActivation.isActive, closing: false })
        }
        close() {
            for (const entry of seen.contexts) if (entry.context === this) entry.closing = true
            return super.close()
        }
    }
    const { start, stop } = AudioBufferSourceNode.prototype
    AudioBufferSourceNode.prototype.start = function (...args) {
        const data = this.buffer.getChannelData(0)
        seen.sources.push({
            node: this,
            stopped: false,
            ended: false,
            duration: this.buffer.duration,
            sampleRate: this.buffer.sampleRate,
            peak: data.reduce((most, sample) => Math.max(most, Math.abs(sample)), 0),
            startedAt: this.context.currentTime,
            endedAt: null,
        })
        const entry = seen.sources.at(-1)
        this.addEventListener('ended', () => {
            entry.ended = true
            entry.endedAt = this.context.currentTime
        })
        return start.apply(this, args)
    }
    AudioBufferSourceNode.prototype.stop = function (...args) {
        for (const entry of seen.sources) if (entry.node === this) entry.stopped = true
        return stop.apply(this, args)
    }
    let gate = null
    seen.heldReads = 0
    seen.holdReads = () => {
        let open
        gate = new Promise((resolve) => (open = resolve))
        seen.releaseReads = () => {
            gate = null
            open()
        }
    }
    const read = Blob.prototype.arrayBuffer
    Blob.prototype.arrayBuffer = async function () {
        if (gate) {
            seen.heldReads += 1
            await gate
        }
        return read.call(this)
    }
    const media = navigator.mediaDevices
    const getUserMedia = media.getUserMedia.bind(media)
    media.getUserMedia = async (constraints) => {
        seen.asked += 1
        const stream = await getUserMedia(constraints)
        seen.tracks.push(...stream.getTracks())
        return stream
    }
}

/** What the page still holds, after giving AudioContext.close() a moment to settle. */
async function held(page) {
    await page
        .waitForFunction(() => window.seen.contexts.every(({ context }) => context.state === 'closed'), null, { timeout: 5000 })
        .catch(() => {})
    return page.evaluate(() => ({
        openContexts: window.seen.contexts.filter(({ context }) => context.state !== 'closed').length,
        liveTracks: window.seen.tracks.filter((track) => track.readyState !== 'ended').length,
        soundingSources: window.seen.sources.filter((source) => !source.stopped && !source.ended).length,
        resetListeners: window.harness.resetListeners(),
    }))
}

export async function runBrowserSpeechProof(owned = { work: null, browser: null }) {
    const summary = []
    const { respond, served } = await createResponder(await contentSecurityPolicy())
    owned.work = await fs.mkdtemp(path.join(os.tmpdir(), 'drover-413-browser-speech-'))
    const fakeMic = path.join(owned.work, 'fake-mic.wav')
    await fs.writeFile(fakeMic, buildSyntheticWav({ durationMs: 1000, frequencyHz: 440 }))
    const { chromium } = await loadPlaywright()
    owned.browser = await chromium.launch({
        executablePath: await chromiumPath(),
        headless: true,
        args: [...launchArgs, `--use-file-for-fake-audio-capture=${fakeMic}`],
    })
    summary.push(`Chromium ${owned.browser.version()}, muted, fake capture device, autoplay needs a gesture`)

    /** One isolated context and page per scenario, checked for CSP, page and network failures. */
    async function scenario(work, { hash = '', violations = [] } = {}) {
        const context = await owned.browser.newContext({ serviceWorkers: 'block' })
        const failures = []
        try {
            await context.grantPermissions(['microphone'], { origin })
            await context.route('**/*', async (route) => {
                const response = await respond(route.request().url())
                if (response) return route.fulfill(response)
                failures.push(`unexpected request ${route.request().url()}`)
                return route.abort()
            })
            await context.addInitScript(observePlatform)
            const page = await context.newPage()
            page.on('pageerror', (error) => failures.push(`page error: ${error.message}`))
            page.on('console', (message) => {
                if (message.type() === 'error' && !violations.length) failures.push(`console: ${message.text()}`)
            })
            await page.goto(`${origin}/${hash}`)
            // A refused unprompted play must settle before anything here counts as activation.
            if (hash) await page.waitForTimeout(refusalMs)
            await page.locator('body[data-ready="true"]').waitFor()
            await work(page)
            assert.deepEqual(await page.evaluate(() => window.seen?.violations ?? []), violations)
            assert.deepEqual(failures, [])
        } finally {
            await context.close()
        }
    }

    await scenario(
        async (page) => {
            const refused = await page.evaluate(() => fetch('data:,x').then(() => 'loaded', () => 'refused'))
            assert.equal(refused, 'refused')
        },
        { violations: ['connect-src'] },
    )
    summary.push('CSP control: the Python policy is enforced (data: fetch refused by connect-src)')

    await scenario(
        async (page) => {
            const run = await page.evaluate(() => window.harness.runs[0].outcome)
            assert.equal(run?.error, 'SpeechPlaybackProblem')
            assert.match(run.message, /blocked audio/)
            assert.deepEqual(await held(page), nothingHeld)
        },
        { hash: '#unprompted' },
    )
    summary.push('gesture control: unprompted playback is refused and its context closed')

    const gestures = {
        Enter: async (page, id) => {
            await page.locator(`#${id}`).focus()
            await page.keyboard.press('Enter')
        },
        Space: async (page, id) => {
            await page.locator(`#${id}`).focus()
            await page.keyboard.press('Space')
        },
        pointer: (page, id) => page.locator(`#${id}`).click(),
    }

    for (const [gesture, kind] of [['Enter', 'wav'], ['pointer', 'wav'], ['Space', 'pcm'], ['pointer', 'pcm']]) {
        await scenario(async (page) => {
            await gestures[gesture](page, `play-${kind}`)
            const run = await page.evaluate(() => window.harness.runs[0].result)
            assert.deepEqual(run, { value: 'ended' })
            const [source] = await page.evaluate(() =>
                window.seen.sources.map(({ node, ...rest }) => rest),
            )
            assert.ok(Math.abs(source.duration - clipMs / 1000) < 0.01, `duration ${source.duration}`)
            assert.ok(source.peak > 0.2, `peak ${source.peak}`)
            assert.ok(source.endedAt - source.startedAt >= clipMs / 1000 - 0.05, 'the clip played in real time')
            if (kind === 'pcm') assert.equal(source.sampleRate, 24000)
            assert.deepEqual(await page.evaluate(() => window.seen.contexts.map((c) => c.inGesture)), [true])
            assert.deepEqual(await held(page), nothingHeld)
            summary.push(
                `playback ${kind.toUpperCase()} by ${gesture}: ${source.duration.toFixed(2)} s clip ended, context closed`,
            )
        })
    }

    for (const gesture of ['Enter', 'pointer']) {
        await scenario(async (page) => {
            const devices = await page.evaluate(async () =>
                (await navigator.mediaDevices.enumerateDevices())
                    .filter((device) => device.kind === 'audioinput')
                    .map((device) => device.label),
            )
            // Checked before anything opens a microphone.
            assert.ok(devices.length && devices.every((label) => /fake/i.test(label)), `inputs: ${devices}`)
            assert.equal(await page.evaluate(() => window.seen.asked), 0, 'nothing opens before start()')
            await gestures[gesture](page, 'record')
            assert.deepEqual(await page.evaluate(() => window.harness.started), { value: 'recording' })
            await page.waitForTimeout(1200)
            const clip = await page.evaluate(() => window.harness.finishRecording())
            assert.ok(clip.bytes > 0 && clip.duration > 0.5, JSON.stringify(clip))
            assert.ok(clip.peak > 0.05, `the clip is silent: ${clip.peak}`)
            assert.equal(clip.limitReached, false)
            assert.deepEqual(await held(page), nothingHeld)
            summary.push(
                `recording by ${gesture}: ${clip.contentType}, ${clip.bytes} bytes, decoded ${clip.duration.toFixed(2)} s, track ended`,
            )

            await gestures[gesture](page, 'record')
            await page.evaluate(() => window.harness.started)
            const cancelled = await page.evaluate(() => window.harness.cancelRecording())
            assert.equal(cancelled.error, 'AbortError')
            assert.deepEqual(await held(page), nothingHeld)

            const early = await page.evaluate(() => window.harness.cancelWhileStarting())
            assert.equal(early.error, 'AbortError')
            await page.waitForFunction(() => window.seen.tracks.length === 3)
            assert.deepEqual(await held(page), nothingHeld)
            const closed = await page.evaluate(() => window.harness.disposed())
            assert.equal(closed.available, false)
            assert.equal(closed.error, 'SpeechProblem')
            assert.equal(await page.evaluate(() => window.seen.asked), 3)
            summary.push(`cancel by ${gesture} session: while recording and while starting, late track ended; dispose refuses`)
        })
    }

    const audible = (page) => page.waitForFunction(() => window.seen.sources.some((s) => !s.stopped && !s.ended))

    await scenario(async (page) => {
        await gestures.pointer(page, 'play-wav')
        await audible(page)
        await gestures.pointer(page, 'play-pcm')
        assert.deepEqual(await page.evaluate(() => window.harness.runs[0].result), { value: 'stopped' })
        await audible(page)
        await page.evaluate(() => window.harness.playFromSecondInstance('wav'))
        assert.deepEqual(await page.evaluate(() => window.harness.runs[1].result), { value: 'stopped' })
        assert.deepEqual(await page.evaluate(() => window.harness.runs[2].result), { value: 'ended' })
        await page.evaluate(() => window.harness.playPending())
        await gestures.pointer(page, 'play-wav')
        assert.deepEqual(await page.evaluate(() => window.harness.runs[3].result), { value: 'stopped' })
        assert.equal(await page.evaluate(() => window.harness.runs[3].signal.aborted), true)
        assert.deepEqual(await page.evaluate(() => window.harness.runs[4].result), { value: 'ended' })
        assert.deepEqual(await held(page), nothingHeld)
    })
    summary.push('replacement: audible, cross-instance and loading runs stopped; load signal aborted')

    await scenario(async (page) => {
        await gestures.pointer(page, 'play-pcm')
        await audible(page)
        await page.evaluate(() => window.harness.reset())
        assert.deepEqual(await page.evaluate(() => window.harness.runs[0].result), { value: 'stopped' })
        assert.deepEqual(await held(page), nothingHeld)
        await page.evaluate(() => window.harness.playPending())
        await page.evaluate(() => window.harness.reset())
        assert.deepEqual(await page.evaluate(() => window.harness.runs[1].result), { value: 'stopped' })
        assert.equal(await page.evaluate(() => window.harness.runs[1].signal.aborted), true)
        assert.deepEqual(await held(page), nothingHeld)
    })
    summary.push('session reset: audible and loading runs stopped, contexts closed, listeners removed')

    await scenario(async (page) => {
        const record = async () => {
            await gestures.pointer(page, 'record')
            assert.deepEqual(await page.evaluate(() => window.harness.started), { value: 'recording' })
        }

        // While permission is pending: the track Chromium hands over afterwards is ended.
        const early = await page.evaluate(() => window.harness.resetWhileStarting())
        assert.equal(early.error, 'AbortError')
        await page.waitForFunction(() => window.seen.tracks.length === 1)
        assert.deepEqual(await held(page), nothingHeld)

        // While recording.
        await record()
        assert.equal((await page.evaluate(() => window.harness.resetRecording())).error, 'AbortError')
        assert.deepEqual(await held(page), nothingHeld)

        // While the finished clip is being read.
        await record()
        await page.waitForTimeout(300)
        await page.evaluate(() => {
            window.seen.holdReads()
            window.harness.stopRecording()
        })
        await page.waitForFunction(() => window.seen.heldReads > 0)
        await page.evaluate(() => window.harness.reset())
        assert.equal((await page.evaluate(() => window.harness.stopped)).error, 'AbortError')
        const late = await page.evaluate(() => {
            window.seen.releaseReads()
            return window.harness.live.stop().then(() => 'audio', (error) => error.name)
        })
        assert.equal(late, 'AbortError')
        assert.deepEqual(await held(page), nothingHeld)

        // The same recorder still records.
        await record()
        await page.waitForTimeout(1200)
        const clip = await page.evaluate(() => window.harness.finishRecording())
        assert.ok(clip.duration > 0.5 && clip.peak > 0.05, JSON.stringify(clip))
        assert.deepEqual(await held(page), nothingHeld)
        assert.equal(await page.evaluate(() => window.seen.asked), 4)
    })
    summary.push(
        'session reset: recording discarded while starting, running and being read, tracks ended, listeners removed, then recorded again',
    )

    await scenario(async (page) => {
        await gestures.pointer(page, 'record')
        await page.evaluate(() => window.harness.started)
        await gestures.pointer(page, 'play-wav')
        await audible(page)
        // Registered after the adapters' own listeners, so it reads what they left behind.
        await page.evaluate(() =>
            window.addEventListener('pagehide', () => {
                sessionStorage.setItem(
                    'left',
                    JSON.stringify({
                        liveTracks: window.seen.tracks.filter((track) => track.readyState !== 'ended').length,
                        // close() settles after the page is gone, so record that it was called.
                        openContexts: window.seen.contexts.filter((entry) => !entry.closing).length,
                        contexts: window.seen.contexts.length,
                        stoppedSources: window.seen.sources.filter((source) => source.stopped).length,
                        sources: window.seen.sources.length,
                        resetListeners: window.harness.resetListeners(),
                    }),
                )
            }),
        )
        const heldBefore = await page.evaluate(() => window.seen.tracks.map((track) => track.readyState))
        assert.deepEqual(heldBefore, ['live'])
        await page.goto(`${origin}/away`)
        const left = JSON.parse(await page.evaluate(() => sessionStorage.getItem('left')))
        assert.deepEqual(left, { liveTracks: 0, openContexts: 0, contexts: 1, stoppedSources: 1, sources: 1, resetListeners: 0 })
    })
    summary.push('pagehide on real navigation: track ended, source stopped, context closing, listeners removed')

    // The same event without unloading, so the settled results and closed context can be read.
    await scenario(async (page) => {
        await gestures.pointer(page, 'record')
        await page.evaluate(() => window.harness.started)
        await gestures.pointer(page, 'play-pcm')
        await audible(page)
        const done = page.evaluate(() => window.harness.live.done.then(() => 'audio', (error) => error.name))
        await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pagehide')))
        assert.equal(await done, 'AbortError')
        assert.deepEqual(await page.evaluate(() => window.harness.runs[0].result), { value: 'stopped' })
        assert.deepEqual(await held(page), nothingHeld)
    })
    summary.push('pagehide dispatched: recording rejected with AbortError, playback stopped, all closed')

    summary.push(`modules exercised: ${[...served].sort().join(', ')}`)
    return summary
}
