// Opt-in repeatable Chromium browser voice integration proof for #1848.
// Exercises the real shared React browser host (index.browser.js) against a
// disposable same-origin loopback sample API, synthetic WebSocket voice frames,
// and Chromium's fake audio device only. Not part of npm test or npm run check.
import assert from 'node:assert/strict'
import { createHash, randomBytes } from 'node:crypto'
import fs from 'node:fs/promises'
import http from 'node:http'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { buildStaticWeb, html } from './build.mjs'
import { chromiumPath, contentSecurityPolicy, loadPlaywright } from './playwright.mjs'

const sampleEmail = 'sample.voice.1848@example.test'
const sampleName = 'Sample Voice 1848'
const sampleSpace = 'Sample voice space 1848'
const sampleBot = 'Sample voice bot 1848'
const sampleHistory = 'Sample 1848 voice thread ready'
const wsGuid = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
const sampleRate = 24000
const maxAudioFrameBytes = 256 * 1024

const invoked = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)

if (invoked) {
    const owned = { work: null, server: null, browser: null }
    let cleaning = null
    const cleanup = () => {
        if (cleaning) return cleaning
        cleaning = (async () => {
            if (owned.browser) await owned.browser.close().catch(() => {})
            if (owned.server) {
                owned.server.closeAllConnections?.()
                await new Promise((resolve) => owned.server.close(() => resolve()))
            }
            if (owned.work) await fs.rm(owned.work, { recursive: true, force: true }).catch(() => {})
        })()
        return cleaning
    }
    for (const signal of ['SIGINT', 'SIGTERM']) {
        process.once(signal, () => {
            void cleanup().finally(() => process.exit(1))
        })
    }
    try {
        const summary = await runBrowserVoiceProof(owned)
        console.log('Browser voice integration proof passed.')
        for (const line of summary) console.log(`- ${line}`)
    } catch (error) {
        console.error(error instanceof Error ? error.stack ?? error.message : error)
        process.exitCode = 1
    } finally {
        await cleanup()
    }
}

export async function runBrowserVoiceProof(owned = { work: null, server: null, browser: null }) {
    const summary = []
    owned.work = await fs.mkdtemp(path.join(os.tmpdir(), 'drover-1848-browser-voice-'))
    const built = await buildStaticWeb({ out: owned.work })
    summary.push(`built static web bundle (${built.manifest.workers} Metro worker, app.js ${built.manifest.files['app.js'].slice(0, 12)})`)

    const password = `Sample-Voice-1848-${randomBytes(9).toString('base64url')}`
    const fixture = await createVoiceSampleServer(password)
    owned.server = fixture.server
    await new Promise((resolve) => fixture.server.listen(0, '127.0.0.1', resolve))
    const origin = `http://127.0.0.1:${fixture.server.address().port}`
    fixture.origin = origin
    fixture.serve = { html: html(), bundle: await fs.readFile(path.join(built.out, 'app.js')) }

    const { chromium } = await loadPlaywright()
    const fakeMicWav = path.join(owned.work, 'fake-mic.wav')
    await fs.writeFile(fakeMicWav, buildSyntheticWav({ durationMs: 1000, frequencyHz: 440 }))
    owned.browser = await chromium.launch({
        executablePath: await chromiumPath(),
        headless: true,
        args: [
            '--use-fake-device-for-media-stream',
            `--use-file-for-fake-audio-capture=${fakeMicWav}`,
            '--mute-audio',
        ],
    })

    // 1. Denied-permission context: verify explicit start, 409 refusal, pre-ready silence,
    //    and browser site-settings wording on NotAllowedError with full cleanup.
    await verifyRefusalAndDeniedPermission(owned.browser, origin, password, fixture, summary)

    // 2. Granted-permission context: verify explicit start, fake audio capture, playback progress,
    //    interrupt with heardMs > 0, mute/unmute, no avatar claims, hangup/release, and repeat + pagehide.
    await verifyLiveVoiceFlow(owned.browser, origin, password, fixture, summary)

    return summary
}

async function verifyRefusalAndDeniedPermission(browser, origin, password, fixture, summary) {
    const context = await browser.newContext({
        viewport: { width: 1280, height: 800 },
        colorScheme: 'dark',
    })
    const cdp = await context.newCDPSession(await context.newPage())
    await cdp.send('Browser.setPermission', {
        origin,
        permission: { name: 'microphone' },
        setting: 'denied',
    })
    await cdp.detach()
    for (const old of context.pages()) await old.close()

    const { page, failures } = await createObservedPage(context, origin)
    try {
        await signInAndOpenChat(page, origin, password)

        // Explicit start: opening chat must never fetch capabilities, probe, socket, mic, or AudioContext.
        const callButton = page.getByRole('button', { name: `Call ${sampleBot}`, exact: true })
        await callButton.waitFor({ timeout: 10000 })
        await page.waitForTimeout(500)
        assert.equal(fixture.state.capabilitiesRequests.length, 0, 'callStatus must not fetch capabilities')
        assert.equal(fixture.state.probeRequests.length, 0, 'callStatus must not probe the call route')
        assert.equal(fixture.state.sockets.length, 0, 'callStatus must not open a WebSocket')
        const beforeStart = await readProbe(page)
        assert.equal(beforeStart.getUserMediaCalls.length, 0, 'callStatus must not prompt for microphone')
        assert.equal(beforeStart.audioContexts.length, 0, 'callStatus must not open Web Audio')
        summary.push('explicit start: idle chat triggered zero capabilities, probe, socket, mic, or AudioContext calls')

        // Probe refusal (409) never opens socket, speaker, or microphone.
        fixture.state.probeMode = 'refuse-409'
        await callButton.click()
        await page.getByText('Couldn’t start the call').waitFor({ timeout: 10000 })
        await page.getByRole('alert').getByText('Sample bot is busy right now.').waitFor({ timeout: 5000 })
        assert.equal(fixture.state.capabilitiesRequests.length, 1)
        assert.equal(fixture.state.probeRequests.length, 1)
        assert.equal(fixture.state.sockets.length, 0, '409 probe refusal must not open a WebSocket')
        const afterRefusal = await readProbe(page)
        assert.equal(afterRefusal.getUserMediaCalls.length, 0, '409 probe refusal must not request microphone')
        assert.equal(afterRefusal.audioContexts.length, 0, '409 probe refusal must not create AudioContext')
        await page.getByRole('button', { name: 'Back to chat', exact: true }).click()
        await callButton.waitFor({ timeout: 5000 })
        summary.push('probe refusal (409): surfaced server title without opening socket, speaker, or microphone')

        // Permission denied: probe returns 426, WebSocket connects, mic stays closed until ready,
        // then NotAllowedError surfaces browser site-settings wording and releases audio + socket.
        fixture.state.probeMode = 'upgrade'
        const socketReady = waitForNextSocket(fixture)
        await callButton.click()
        const socket = await socketReady
        assert.equal(socket.query, 'vf=bin&va=1', 'browser socket must never request avatar=1')
        assert.equal(socket.origin, origin, 'browser socket must send same-origin Origin header')
        assert.equal(socket.hasSessionCookie, true, 'browser socket must carry same-origin Session cookie')
        assert.equal(socket.hasAuthorization, false, 'browser socket must not send Authorization header')

        // Wait briefly before sending ready to prove getUserMedia waits for ready.
        await page.waitForTimeout(250)
        const beforeReady = await readProbe(page)
        assert.equal(beforeReady.getUserMediaCalls.length, 0, 'microphone must not open before ready')

        socket.sendText({ type: 'ready', model: 'sample-voice-1848', voice: 'sample-voice' })
        await page.getByText('Couldn’t start the call').waitFor({ timeout: 10000 })
        await page
            .getByRole('alert')
            .getByText("DroverHand is not allowed to use the microphone. Allow it for this site in the browser's site settings, then try again.")
            .waitFor({ timeout: 5000 })

        await socket.closed
        await waitForAllAudioReleased(page)
        const afterDenied = await readProbe(page)
        assert.equal(afterDenied.getUserMediaCalls.length, 1, 'getUserMedia must run once after ready')
        assert.equal(afterDenied.getUserMediaCalls[0].status, 'rejected')
        assert.equal(afterDenied.getUserMediaCalls[0].errorName, 'NotAllowedError')
        assert.equal(afterDenied.liveTracks, 0, 'no live MediaStream tracks may remain after denial')
        assert.equal(afterDenied.openContexts, 0, 'all AudioContexts must close after denial')
        assert.equal(afterDenied.cspViolations.length, 0, `CSP violations: ${JSON.stringify(afterDenied.cspViolations)}`)
        assert.equal(failures.length, 0, failures.join('\n'))
        summary.push('permission denial: held getUserMedia until ready, showed browser site-settings sentence, closed socket and Web Audio')
    } finally {
        await context.close()
    }
}

async function verifyLiveVoiceFlow(browser, origin, password, fixture, summary) {
    fixture.resetCounters()
    fixture.state.probeMode = 'upgrade'
    const context = await browser.newContext({
        viewport: { width: 1280, height: 800 },
        colorScheme: 'dark',
    })
    await context.grantPermissions(['microphone'], { origin })

    const { page, failures } = await createObservedPage(context, origin)
    try {
        await signInAndOpenChat(page, origin, password)

        const callButton = page.getByRole('button', { name: `Call ${sampleBot}`, exact: true })
        await callButton.waitFor({ timeout: 10000 })
        await page.waitForTimeout(400)
        assert.equal(fixture.state.capabilitiesRequests.length, 0)
        assert.equal(fixture.state.probeRequests.length, 0)
        assert.equal((await readProbe(page)).getUserMediaCalls.length, 0)

        // Cancel while connecting (before ready): must send no hangup frame, never prompt, and close audio + socket.
        const cancelSocketPromise = waitForNextSocket(fixture)
        await callButton.click()
        const cancelSocket = await cancelSocketPromise
        await page.getByText('Connecting…').waitFor({ timeout: 5000 })
        assert.equal((await readProbe(page)).getUserMediaCalls.length, 0, 'connecting call must not prompt before ready')
        await page.getByRole('button', { name: 'Hang up', exact: true }).click()
        await cancelSocket.closed
        await callButton.waitFor({ timeout: 5000 })
        await waitForAllAudioReleased(page)
        assert.equal(
            cancelSocket.textFrames.some((frame) => frame.type === 'hangup'),
            false,
            'cancelling while connecting must not send a hangup frame',
        )
        assert.equal((await readProbe(page)).getUserMediaCalls.length, 0, 'cancelled connecting call must never call getUserMedia')
        summary.push('cancel while connecting: closed socket and speaker without hangup frame or microphone prompt')

        // Start call explicitly.
        fixture.resetCounters()
        const firstSocketPromise = waitForNextSocket(fixture)
        await callButton.click()
        const socket = await firstSocketPromise

        // Verify capabilities & probe wire boundaries.
        assert.equal(fixture.state.capabilitiesRequests.length, 1)
        assert.equal(fixture.state.capabilitiesRequests[0].hasAuthorization, false)
        assert.equal(fixture.state.capabilitiesRequests[0].hasXsrf, false)
        assert.equal(fixture.state.probeRequests.length, 1)
        assert.equal(fixture.state.probeRequests[0].hasUpgrade, false)
        assert.equal(fixture.state.probeRequests[0].hasAuthorization, false)
        assert.equal(fixture.state.probeRequests[0].hasXsrf, false)

        // Even though /call/capabilities returned {"videoAvailable": true}, browser never requests avatar=1.
        assert.equal(socket.query, 'vf=bin&va=1')
        assert.equal(socket.query.includes('avatar=1'), false)
        assert.equal(socket.query.includes('video=narrow'), false)

        // Still zero getUserMedia calls before ready.
        assert.equal((await readProbe(page)).getUserMediaCalls.length, 0)
        await page.getByText('Connecting…').waitFor({ timeout: 5000 })

        // Server sends ready -> Chromium opens fake audio capture device.
        socket.sendText({ type: 'ready', model: 'sample-voice-1848', voice: 'sample-voice' })
        await page.getByText('Listening', { exact: true }).waitFor({ timeout: 10000 })

        // No avatar claims in the call UI even though capabilities answered videoAvailable: true.
        assert.equal(await page.getByRole('button', { name: /video/i }).count(), 0, 'browser host must not show a video toggle')

        // Wait for real Chromium fake audio PCM16 binary frames to arrive on the loopback WebSocket.
        await waitUntil(() => socket.binaryFrames.length >= 3 && socket.binaryBytes >= 2400, 10000, 'Chromium fake audio PCM capture frames')
        for (const frame of socket.binaryFrames) {
            assert.ok(frame.byteLength > 0 && frame.byteLength <= maxAudioFrameBytes, `invalid PCM frame size ${frame.byteLength}`)
            assert.equal(frame.byteLength % 2, 0, 'PCM16 frames must have even byte length')
        }
        const capturedNonZero = socket.binaryFrames.some((frame) => hasNonZeroSample(frame))
        assert.equal(capturedNonZero, true, 'Chromium fake audio device must emit non-silent PCM16 samples')

        const afterReady = await readProbe(page)
        assert.equal(afterReady.getUserMediaCalls.length, 1)
        assert.equal(afterReady.getUserMediaCalls[0].status, 'resolved')
        assert.deepEqual(afterReady.getUserMediaCalls[0].constraints, {
            audio: {
                channelCount: 1,
                echoCancellation: true,
                noiseSuppression: true,
                autoGainControl: true,
            },
        })
        assert.ok(afterReady.liveTracks >= 1, 'expected an active fake MediaStream track during call')
        assert.ok(afterReady.openContexts >= 2, 'expected both speaker and microphone AudioContexts during call')
        summary.push(
            `capture: Chromium fake audio streamed ${socket.binaryFrames.length} PCM16 frames (${socket.binaryBytes} bytes) after ready`,
        )

        // Mute suppresses outbound PCM without sending a mute frame; Unmute resumes capture.
        await page.getByRole('button', { name: 'Mute', exact: true }).click()
        await page.getByText('Muted', { exact: true }).waitFor({ timeout: 5000 })
        await page.waitForTimeout(250)
        const mutedCount = socket.binaryFrames.length
        await page.waitForTimeout(450)
        assert.equal(socket.binaryFrames.length, mutedCount, 'muted browser call must not transmit PCM frames')
        assert.equal(
            socket.textFrames.some((frame) => frame.type === 'mute'),
            false,
            'mute must stay local and never send a mute frame',
        )
        await page.getByRole('button', { name: 'Unmute', exact: true }).click()
        await page.getByText('Listening', { exact: true }).waitFor({ timeout: 5000 })
        await waitUntil(() => socket.binaryFrames.length > mutedCount, 5000, 'PCM capture resume after unmute')

        // Bot speech + synthetic PCM16 audio playback progress + synthetic avatar frame resilience.
        socket.sendText({ type: 'person_said', text: 'Sample voice question 1848' })
        await page.getByText('Thinking', { exact: true }).waitFor({ timeout: 5000 })
        await page.getByText('You: Sample voice question 1848').waitFor({ timeout: 5000 })

        socket.sendText({ type: 'bot_saying', text: 'Sample spoken reply 1848' })
        const totalAnswerMs = 3000
        const chunks = generateSyntheticPcmChunks({ durationMs: totalAnswerMs, chunkMs: 40, frequencyHz: 440 })
        for (const chunk of chunks) socket.sendBinary(chunk)

        // Send a synthetic binary avatar frame even though browser never asked for video:
        // must not break voice playback or expose avatar UI.
        socket.sendBinary(buildSyntheticAvatarFrame({ answer: 1n, audioMs: 120 }))

        await page.getByText('Speaking', { exact: true }).waitFor({ timeout: 5000 })
        await page.getByText(`${sampleBot}: Sample spoken reply 1848`).waitFor({ timeout: 5000 })

        // Verify real Web Audio playback clock advances on the speaker AudioContext.
        const speakerIndex = await page.evaluate(() => {
            const contexts = window.__droverVoiceProbe.audioContexts
            for (let i = contexts.length - 1; i >= 0; i -= 1) {
                if (contexts[i].startedSources > 0) return i
            }
            return -1
        })
        assert.ok(speakerIndex >= 0, 'expected an active speaker AudioContext scheduling synthetic PCM')
        const baselineSpeakerTime = await page.evaluate((idx) => {
            const speaker = window.__droverVoiceProbe.audioContexts[idx]
            return speaker ? speaker.currentTime() : 0
        }, speakerIndex)
        await page.waitForFunction(
            ({ idx, start }) => {
                const speaker = window.__droverVoiceProbe.audioContexts[idx]
                return Boolean(
                    speaker &&
                        speaker.state() === 'running' &&
                        speaker.startedSources >= 10 &&
                        speaker.currentTime() - start >= 0.35,
                )
            },
            { idx: speakerIndex, start: baselineSpeakerTime },
            { timeout: 5000 },
        )
        const playbackSnapshot = await readProbe(page)
        const speakerSnapshot = playbackSnapshot.audioContexts[speakerIndex]
        assert.ok(speakerSnapshot.startedSources >= chunks.length, 'all synthetic PCM chunks should schedule on Web Audio')
        summary.push(
            `playback progress: Web Audio scheduled ${speakerSnapshot.startedSources} buffers and advanced speaker currentTime to ${speakerSnapshot.currentTime.toFixed(2)}s`,
        )

        // Interrupt mid-answer: server sends person_started -> browser flushes speaker & sends interrupt(heardMs).
        socket.sendText({ type: 'person_started' })
        await waitUntil(
            () => socket.textFrames.some((frame) => frame.type === 'interrupt'),
            5000,
            'interrupt frame after person_started',
        )
        const interruptFrame = socket.textFrames.find((frame) => frame.type === 'interrupt')
        assert.ok(interruptFrame, 'expected interrupt text frame')
        assert.equal(typeof interruptFrame.heardMs, 'number', 'interrupt must carry numeric heardMs')
        assert.ok(
            interruptFrame.heardMs >= 200 && interruptFrame.heardMs < totalAnswerMs - 50,
            `expected mid-answer heardMs in [200, ${totalAnswerMs - 50}), got ${interruptFrame.heardMs}`,
        )

        // Stale bot audio/captions sent before the next person_said must be dropped.
        socket.sendText({ type: 'bot_saying', text: 'STALE DROPPED CAPTION 1848' })
        socket.sendBinary(chunks[0])
        await page.getByText('Listening', { exact: true }).waitFor({ timeout: 5000 })
        await page.waitForTimeout(350)
        assert.equal(await page.getByText('STALE DROPPED CAPTION 1848').count(), 0, 'stale caption after interrupt must be dropped')
        const afterInterrupt = await readProbe(page)
        assert.ok(afterInterrupt.audioContexts[speakerIndex].stoppedSources >= 1, 'interrupt must stop remaining scheduled speaker buffers')
        summary.push(
            `interrupt: sent interrupt with heardMs=${interruptFrame.heardMs}ms (< ${totalAnswerMs}ms), stopped ${afterInterrupt.audioContexts[speakerIndex].stoppedSources} queued speaker buffers, dropped stale tail`,
        )

        // Second answer after interrupt verifies per-answer heardMs resets cleanly.
        socket.sendText({ type: 'person_said', text: 'Sample follow-up 1848' })
        await page.getByText('You: Sample follow-up 1848').waitFor({ timeout: 5000 })
        socket.sendText({ type: 'bot_saying', text: 'Sample second reply 1848' })
        const secondAnswerMs = 2400
        const secondChunks = generateSyntheticPcmChunks({ durationMs: secondAnswerMs, chunkMs: 40, frequencyHz: 523 })
        for (const chunk of secondChunks) socket.sendBinary(chunk)
        await page.getByText(`${sampleBot}: Sample second reply 1848`).waitFor({ timeout: 5000 })
        const secondBaseTime = await page.evaluate((idx) => window.__droverVoiceProbe.audioContexts[idx].currentTime(), speakerIndex)
        await page.waitForFunction(
            ({ idx, start }) => window.__droverVoiceProbe.audioContexts[idx].currentTime() - start >= 0.25,
            { idx: speakerIndex, start: secondBaseTime },
            { timeout: 5000 },
        )
        socket.sendText({ type: 'person_started' })
        await waitUntil(
            () => socket.textFrames.filter((frame) => frame.type === 'interrupt').length >= 2,
            5000,
            'second interrupt frame after follow-up answer',
        )
        const secondInterrupt = socket.textFrames.filter((frame) => frame.type === 'interrupt')[1]
        assert.ok(
            secondInterrupt.heardMs >= 150 && secondInterrupt.heardMs < secondAnswerMs - 50,
            `expected per-answer second heardMs in [150, ${secondAnswerMs - 50}), got ${secondInterrupt.heardMs}`,
        )
        summary.push(
            `second answer interrupt: per-answer heardMs reset cleanly (${secondInterrupt.heardMs}ms < ${secondAnswerMs}ms)`,
        )

        // Confirm synthetic binary avatar frame was acknowledged per protocol without video_on or avatar UI claims.
        await waitUntil(
            () => socket.textFrames.some((frame) => frame.type === 'avatar_ack' && frame.frames === 1),
            5000,
            'avatar_ack for synthetic binary avatar frame',
        )
        assert.equal(
            socket.textFrames.some((frame) => frame.type === 'video_on'),
            false,
            'browser host must never send video_on',
        )
        assert.equal(await page.getByRole('button', { name: /video/i }).count(), 0)
        summary.push('no avatar claims: capabilities videoAvailable=true stayed audio-only (vf=bin&va=1, no video toggle, no video_on)')

        // Hang up: sends hangup frame, closes socket, stops all tracks, closes all AudioContexts.
        await page.getByRole('button', { name: 'Hang up', exact: true }).click()
        await waitUntil(() => socket.textFrames.some((frame) => frame.type === 'hangup'), 5000, 'hangup frame on Hang up')
        await socket.closed
        await callButton.waitFor({ timeout: 5000 })
        await waitForAllAudioReleased(page)
        const afterHangup = await readProbe(page)
        assert.equal(afterHangup.liveTracks, 0, 'Hang up must stop every MediaStreamTrack')
        assert.equal(afterHangup.openContexts, 0, 'Hang up must close every AudioContext')
        summary.push('hangup/release: sent hangup, closed WebSocket, ended all MediaStreamTracks, closed all AudioContexts')

        // Repeatability + keyboard start + pagehide release: start a second call with Enter, then leave page.
        const secondSocketPromise = waitForNextSocket(fixture)
        await callButton.focus()
        await page.keyboard.press('Enter')
        const secondSocket = await secondSocketPromise
        assert.equal(secondSocket.query, 'vf=bin&va=1')
        secondSocket.sendText({ type: 'ready', model: 'sample-voice-1848', voice: 'sample-voice' })
        await page.getByText('Listening', { exact: true }).waitFor({ timeout: 10000 })
        await page.goto('about:blank')
        await waitUntil(() => secondSocket.textFrames.some((frame) => frame.type === 'hangup'), 5000, 'hangup frame on pagehide')
        await secondSocket.closed
        summary.push('repeat + pagehide: keyboard-started second call connected cleanly and sent hangup + closed socket on page exit')

        assert.equal(afterHangup.cspViolations.length, 0, `CSP violations: ${JSON.stringify(afterHangup.cspViolations)}`)
        assert.equal(failures.length, 0, failures.join('\n'))
    } finally {
        await context.close()
    }
}

async function createObservedPage(context, origin) {
    const page = await context.newPage()
    await page.addInitScript(() => {
        const probe = {
            cspViolations: [],
            getUserMediaCalls: [],
            audioContexts: [],
        }
        window.__droverVoiceProbe = probe

        document.addEventListener('securitypolicyviolation', (event) => {
            probe.cspViolations.push({
                violatedDirective: event.violatedDirective,
                effectiveDirective: event.effectiveDirective,
                blockedURI: event.blockedURI,
                sourceFile: event.sourceFile,
            })
        })

        const mediaDevices = navigator.mediaDevices
        if (mediaDevices && typeof mediaDevices.getUserMedia === 'function') {
            const nativeGetUserMedia = mediaDevices.getUserMedia.bind(mediaDevices)
            mediaDevices.getUserMedia = async (constraints) => {
                const record = {
                    constraints: constraints ? JSON.parse(JSON.stringify(constraints)) : null,
                    status: 'pending',
                    errorName: null,
                    tracks: [],
                }
                probe.getUserMediaCalls.push(record)
                try {
                    const stream = await nativeGetUserMedia(constraints)
                    record.status = 'resolved'
                    record.tracks = stream.getTracks()
                    return stream
                } catch (error) {
                    record.status = 'rejected'
                    record.errorName = error && typeof error === 'object' && typeof error.name === 'string' ? error.name : String(error)
                    throw error
                }
            }
        }

        const NativeAudioContext = window.AudioContext || window.webkitAudioContext
        if (typeof NativeAudioContext === 'function') {
            class ObservedAudioContext extends NativeAudioContext {
                constructor(options) {
                    super(options)
                    const entry = {
                        sampleRate: this.sampleRate,
                        state: () => this.state,
                        currentTime: () => this.currentTime,
                        startedSources: 0,
                        stoppedSources: 0,
                    }
                    probe.audioContexts.push(entry)
                    const nativeCreateBufferSource = this.createBufferSource.bind(this)
                    this.createBufferSource = () => {
                        const source = nativeCreateBufferSource()
                        const nativeStart = source.start.bind(source)
                        const nativeStop = source.stop.bind(source)
                        source.start = (...args) => {
                            entry.startedSources += 1
                            return nativeStart(...args)
                        }
                        source.stop = (...args) => {
                            entry.stoppedSources += 1
                            return nativeStop(...args)
                        }
                        return source
                    }
                }
            }
            window.AudioContext = ObservedAudioContext
            if ('webkitAudioContext' in window) window.webkitAudioContext = ObservedAudioContext
        }
    })

    const failures = []
    page.on('pageerror', (error) => failures.push(`pageerror: ${String(error)}`))
    page.on('request', (request) => {
        const url = request.url()
        if (url === 'about:blank') return
        if (!url.startsWith(origin + '/') && url !== origin) {
            failures.push(`unexpected external request: ${request.method()} ${url}`)
        }
    })
    page.on('response', (response) => {
        const url = new URL(response.url())
        const status = response.status()
        if (url.pathname === '/api/setup' && status === 404 && response.request().method() === 'GET') return
        if (url.pathname === '/api/session' && status === 401 && response.request().method() === 'GET') return
        if (url.pathname.endsWith('/call') && (status === 426 || status === 409) && response.request().method() === 'GET') return
        if (status >= 400) {
            failures.push(`${status} ${response.request().method()} ${response.url()}`)
        }
    })
    page.on('console', (message) => {
        if (message.type() !== 'error') return
        const text = message.text()
        const loc = message.location().url
        if (loc === origin + '/api/session' && text.includes('401')) return
        if (loc === origin + '/api/setup' && text.includes('404')) return
        if (loc.startsWith(origin + '/api/spaces/') && loc.endsWith('/call') && (text.includes('426') || text.includes('409'))) return
        failures.push(`console.error (${loc}): ${text}`)
    })
    return { page, failures }
}

async function signInAndOpenChat(page, origin, password) {
    await page.goto(origin, { waitUntil: 'networkidle' })
    await page.getByLabel('Email address').waitFor({ timeout: 15000 })
    await page.getByLabel('Email address').fill(sampleEmail)
    await page.getByLabel('Password').fill(password)
    await page.getByRole('button', { name: 'Sign in' }).click()
    await page.getByText(sampleBot).first().waitFor({ timeout: 15000 })
    await page.getByText(sampleHistory).waitFor({ timeout: 15000 })
}

async function readProbe(page) {
    return page.evaluate(() => {
        const p = window.__droverVoiceProbe
        const tracks = p.getUserMediaCalls.flatMap((call) => call.tracks.map((track) => track.readyState))
        const contexts = p.audioContexts.map((ctx) => ({
            sampleRate: ctx.sampleRate,
            state: ctx.state(),
            currentTime: ctx.currentTime(),
            startedSources: ctx.startedSources,
            stoppedSources: ctx.stoppedSources,
        }))
        return {
            cspViolations: [...p.cspViolations],
            getUserMediaCalls: p.getUserMediaCalls.map((call) => ({
                constraints: call.constraints,
                status: call.status,
                errorName: call.errorName,
                trackStates: call.tracks.map((track) => track.readyState),
            })),
            audioContexts: contexts,
            liveTracks: tracks.filter((state) => state !== 'ended').length,
            openContexts: contexts.filter((ctx) => ctx.state !== 'closed').length,
        }
    })
}

async function waitForAllAudioReleased(page) {
    await page.waitForFunction(
        () => {
            const p = window.__droverVoiceProbe
            const tracks = p.getUserMediaCalls.flatMap((call) => call.tracks)
            const liveTracks = tracks.filter((track) => track.readyState !== 'ended').length
            const openContexts = p.audioContexts.filter((ctx) => ctx.state() !== 'closed').length
            return liveTracks === 0 && openContexts === 0
        },
        undefined,
        { timeout: 5000 },
    )
}

async function createVoiceSampleServer(password) {
    const spaceId = 'space-sample-voice-1848'
    const botId = 'bot-sample-voice-1848'
    const threadId = 'thread-sample-voice-1848'
    const userId = 'user-sample-voice-1848'
    const antiforgery = randomBytes(24).toString('base64url')
    const sessionCookie = randomBytes(24).toString('base64url')
    const callRoute = `/api/spaces/${spaceId}/threads/${threadId}/call`
    const capabilitiesRoute = `${callRoute}/capabilities`

    const state = {
        signedIn: false,
        probeMode: 'upgrade',
        capabilitiesRequests: [],
        probeRequests: [],
        sockets: [],
        socketWaiters: [],
    }
    const policy = await contentSecurityPolicy()
    const fixture = {
        origin: '',
        state,
        server: null,
        serve: { html: '', bundle: Buffer.alloc(0) },
        resetCounters() {
            state.capabilitiesRequests = []
            state.probeRequests = []
            state.sockets = []
            state.socketWaiters = []
        },
    }

    fixture.server = http.createServer(async (request, response) => {
        response.setHeader('Content-Security-Policy', policy)
        response.setHeader('X-Content-Type-Options', 'nosniff')
        response.setHeader('Referrer-Policy', 'no-referrer')
        response.setHeader('X-Frame-Options', 'DENY')
        response.setHeader('Cache-Control', 'no-store')
        const url = new URL(request.url ?? '/', 'http://127.0.0.1')
        try {
            if (url.pathname === '/' || url.pathname === '/index.html') {
                response.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' })
                response.end(fixture.serve.html)
                return
            }
            if (url.pathname === '/app.js') {
                response.writeHead(200, { 'Content-Type': 'text/javascript; charset=utf-8' })
                response.end(fixture.serve.bundle)
                return
            }
            if (url.pathname === '/favicon.ico') {
                response.writeHead(204)
                response.end()
                return
            }
            await handleApi(request, response, url, {
                password,
                spaceId,
                botId,
                threadId,
                userId,
                antiforgery,
                sessionCookie,
                callRoute,
                capabilitiesRoute,
                state,
            })
        } catch {
            if (!response.headersSent) response.writeHead(500, { 'Content-Type': 'text/plain' })
            response.end('The sample server could not handle the request.')
        }
    })

    fixture.server.on('upgrade', (request, socket, head) => {
        const url = new URL(request.url ?? '/', 'http://127.0.0.1')
        const hasSessionCookie = readSessionCookie(request.headers.cookie) === sessionCookie
        if (
            url.pathname !== callRoute ||
            !state.signedIn ||
            !hasSessionCookie ||
            request.headers.origin !== fixture.origin
        ) {
            socket.write('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n')
            socket.destroy()
            return
        }
        const session = acceptWebSocket(request, socket, head, {
            query: url.search.slice(1),
            origin: request.headers.origin,
            hasSessionCookie,
            hasAuthorization: 'authorization' in request.headers,
        })
        state.sockets.push(session)
        const waiter = state.socketWaiters.shift()
        if (waiter) waiter(session)
    })

    return fixture
}

async function handleApi(request, response, url, fixture) {
    const sessionCookie = readSessionCookie(request.headers.cookie)
    if (url.pathname === '/api/antiforgery' && request.method === 'GET') {
        response.writeHead(204, {
            'Set-Cookie': `XSRF-TOKEN=${fixture.antiforgery}; Path=/; SameSite=Lax`,
        })
        response.end()
        return
    }
    if (url.pathname === '/api/session' && request.method === 'GET') {
        if (!fixture.state.signedIn || sessionCookie !== fixture.sessionCookie) {
            json(response, 401, { title: 'Sign in to continue.' })
            return
        }
        json(response, 200, sessionBody(fixture))
        return
    }
    if (url.pathname === '/api/register' && request.method === 'GET') {
        return json(response, 200, { termsVersion: 'sample' })
    }
    if (url.pathname === '/api/setup') {
        json(response, 404, {})
        return
    }
    if (url.pathname === '/api/sign-in' && request.method === 'POST') {
        requireAntiforgery(request, fixture)
        const body = await readJson(request)
        if (body?.email !== sampleEmail || body?.password !== fixture.password) {
            json(response, 401, { title: 'The email or password is wrong.' })
            return
        }
        fixture.state.signedIn = true
        response.writeHead(200, {
            'Content-Type': 'application/json',
            'Set-Cookie': [
                `Session=${fixture.sessionCookie}; Path=/; SameSite=Lax`,
                `XSRF-TOKEN=${fixture.antiforgery}; Path=/; SameSite=Lax`,
            ],
        })
        response.end(JSON.stringify(sessionBody(fixture)))
        return
    }
    if (url.pathname === '/api/account/appearance' && request.method === 'GET') {
        json(response, 200, { themeId: 'daybreak', mode: 'system', accent: 'theme', liveness: 'trail-ticker' })
        return
    }
    if (!fixture.state.signedIn || sessionCookie !== fixture.sessionCookie) {
        json(response, 401, { title: 'Sign in to continue.' })
        return
    }
    const space = `/api/spaces/${fixture.spaceId}`
    if (url.pathname === `${space}/themes` && request.method === 'GET') return json(response, 200, [])
    if (url.pathname === `${space}/voice/options` && request.method === 'GET') {
        const empty = { sources: [] }
        return json(response, 200, { listen: empty, speak: empty, live: empty, limits: {} })
    }
    if (url.pathname === `${space}/bots` && request.method === 'GET') {
        json(response, 200, [
            {
                id: fixture.botId,
                name: sampleBot,
                handle: 'sample-voice-bot-1848',
                status: 'ready',
                model: 'sample-voice-1848',
            },
        ])
        return
    }
    if (url.pathname === `${space}/threads` && request.method === 'GET') {
        json(response, 200, [threadBody(fixture)])
        return
    }
    if (url.pathname === `${space}/bots/${fixture.botId}/main-thread` && request.method === 'PUT') {
        requireAntiforgery(request, fixture)
        json(response, 200, threadBody(fixture))
        return
    }
    if (url.pathname === `${space}/threads/${fixture.threadId}` && request.method === 'GET') {
        json(response, 200, threadBody(fixture))
        return
    }
    if (url.pathname === `${space}/threads/${fixture.threadId}/messages/page` && request.method === 'GET') {
        json(response, 200, {
            messages: [
                {
                    id: 'msg-sample-voice-1',
                    role: 'assistant',
                    createdAt: '2026-12-19T11:00:00Z',
                    position: 1,
                    parts: [{ kind: 'text', text: sampleHistory }],
                },
            ],
            hasEarlier: false,
        })
        return
    }
    if (url.pathname === `${space}/threads/${fixture.threadId}/seen` && request.method === 'PUT') {
        requireAntiforgery(request, fixture)
        response.writeHead(204)
        response.end()
        return
    }
    if (url.pathname === fixture.capabilitiesRoute && request.method === 'GET') {
        fixture.state.capabilitiesRequests.push({
            hasAuthorization: 'authorization' in request.headers,
            hasXsrf: 'x-xsrf-token' in request.headers,
        })
        // Deliberately advertise videoAvailable: true to prove the browser host stays voice-only.
        json(response, 200, { videoAvailable: true })
        return
    }
    if (url.pathname === fixture.callRoute && request.method === 'GET') {
        fixture.state.probeRequests.push({
            hasUpgrade: 'upgrade' in request.headers,
            hasAuthorization: 'authorization' in request.headers,
            hasXsrf: 'x-xsrf-token' in request.headers,
        })
        if (fixture.state.probeMode === 'refuse-409') {
            response.writeHead(409, { 'Content-Type': 'application/problem+json' })
            response.end(JSON.stringify({ title: 'Sample bot is busy right now.' }))
            return
        }
        response.writeHead(426, { 'Content-Type': 'application/problem+json', Upgrade: 'websocket' })
        response.end(JSON.stringify({ title: 'Upgrade Required' }))
        return
    }
    if (url.pathname === `${space}/stream` && request.method === 'GET') {
        response.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' })
        response.write(': sample 1848 voice stream\n\n')
        request.on('close', () => response.end())
        return
    }
    json(response, 404, { title: `No sample route for ${request.method} ${url.pathname}` })
}

/** Pure-Node RFC 6455 WebSocket server session over an upgraded loopback TCP socket. */
export function acceptWebSocket(request, socket, head, meta = {}) {
    const key = request.headers['sec-websocket-key']
    if (typeof key !== 'string' || !key) {
        socket.write('HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n')
        socket.destroy()
        throw new Error('Missing Sec-WebSocket-Key')
    }
    const accept = createHash('sha1').update(key + wsGuid).digest('base64')
    socket.write(
        'HTTP/1.1 101 Switching Protocols\r\n' +
            'Upgrade: websocket\r\n' +
            'Connection: Upgrade\r\n' +
            `Sec-WebSocket-Accept: ${accept}\r\n\r\n`,
    )

    let resolveClosed
    const closed = new Promise((resolve) => {
        resolveClosed = resolve
    })
    const session = {
        ...meta,
        textFrames: [],
        binaryFrames: [],
        binaryBytes: 0,
        closed,
        sendText(frame) {
            if (socket.destroyed || !socket.writable) return
            socket.write(encodeServerWsFrame(0x1, Buffer.from(JSON.stringify(frame), 'utf8')))
        },
        sendBinary(bytes) {
            if (socket.destroyed || !socket.writable) return
            socket.write(encodeServerWsFrame(0x2, Buffer.from(bytes.buffer, bytes.byteOffset, bytes.byteLength)))
        },
        close() {
            if (socket.destroyed) return
            if (socket.writable) socket.write(encodeServerWsFrame(0x8, Buffer.alloc(0)))
            socket.end()
        },
    }

    const parser = createClientWsParser({
        onText(text) {
            try {
                session.textFrames.push(JSON.parse(text))
            } catch {
                session.textFrames.push({ raw: text })
            }
        },
        onBinary(bytes) {
            session.binaryFrames.push(bytes)
            session.binaryBytes += bytes.byteLength
        },
        onPing(payload) {
            if (!socket.destroyed && socket.writable) socket.write(encodeServerWsFrame(0xa, payload))
        },
        onClose() {
            if (!socket.destroyed && socket.writable) socket.write(encodeServerWsFrame(0x8, Buffer.alloc(0)))
            socket.end()
            resolveClosed()
        },
    })

    socket.on('data', (chunk) => parser.push(chunk))
    socket.on('end', () => resolveClosed())
    socket.on('close', () => resolveClosed())
    socket.on('error', () => resolveClosed())
    if (head && head.length > 0) parser.push(head)
    return session
}

/** Encodes one unmasked RFC 6455 server-to-client WebSocket frame. */
export function encodeServerWsFrame(opcode, payload) {
    const length = payload.length
    let header
    if (length < 126) {
        header = Buffer.alloc(2)
        header[0] = 0x80 | (opcode & 0x0f)
        header[1] = length
    } else if (length <= 0xffff) {
        header = Buffer.alloc(4)
        header[0] = 0x80 | (opcode & 0x0f)
        header[1] = 126
        header.writeUInt16BE(length, 2)
    } else {
        header = Buffer.alloc(10)
        header[0] = 0x80 | (opcode & 0x0f)
        header[1] = 127
        header.writeBigUInt64BE(BigInt(length), 2)
    }
    return Buffer.concat([header, payload])
}

/** Stateful RFC 6455 client-to-server WebSocket frame parser (masked frames & continuations). */
export function createClientWsParser(handlers) {
    let buffer = Buffer.alloc(0)
    let fragmentOpcode = null
    let fragments = []

    return {
        push(chunk) {
            buffer = buffer.length === 0 ? Buffer.from(chunk) : Buffer.concat([buffer, chunk])
            while (buffer.length >= 2) {
                const fin = (buffer[0] & 0x80) !== 0
                const opcode = buffer[0] & 0x0f
                const masked = (buffer[1] & 0x80) !== 0
                let length = buffer[1] & 0x7f
                let offset = 2
                if (length === 126) {
                    if (buffer.length < 4) return
                    length = buffer.readUInt16BE(2)
                    offset = 4
                } else if (length === 127) {
                    if (buffer.length < 10) return
                    length = Number(buffer.readBigUInt64BE(2))
                    offset = 10
                }
                const maskOffset = offset
                if (masked) offset += 4
                if (buffer.length < offset + length) return
                const payload = Buffer.allocUnsafe(length)
                buffer.copy(payload, 0, offset, offset + length)
                if (masked) {
                    for (let i = 0; i < length; i += 1) {
                        payload[i] ^= buffer[maskOffset + (i & 3)]
                    }
                }
                buffer = buffer.subarray(offset + length)

                if (opcode === 0x8) {
                    handlers.onClose?.()
                    return
                }
                if (opcode === 0x9) {
                    handlers.onPing?.(payload)
                    continue
                }
                if (opcode === 0xa) continue

                const dataOpcode = opcode === 0x0 ? fragmentOpcode : opcode
                if (opcode !== 0x0) {
                    fragmentOpcode = opcode
                    fragments = []
                }
                fragments.push(payload)
                if (fin) {
                    const complete = fragments.length === 1 ? fragments[0] : Buffer.concat(fragments)
                    fragmentOpcode = null
                    fragments = []
                    if (dataOpcode === 0x1) handlers.onText?.(complete.toString('utf8'))
                    else if (dataOpcode === 0x2) handlers.onBinary?.(new Uint8Array(complete))
                }
            }
        },
    }
}

/** Generates deterministic synthetic 24 kHz mono PCM16 LE sine-wave chunks. */
export function generateSyntheticPcmChunks({ durationMs = 1600, chunkMs = 40, frequencyHz = 440 } = {}) {
    const totalSamples = Math.round((sampleRate * durationMs) / 1000)
    const samplesPerChunk = Math.round((sampleRate * chunkMs) / 1000)
    const chunks = []
    for (let start = 0; start < totalSamples; start += samplesPerChunk) {
        const count = Math.min(samplesPerChunk, totalSamples - start)
        const bytes = new Uint8Array(count * 2)
        const view = new DataView(bytes.buffer)
        for (let i = 0; i < count; i += 1) {
            const sample = Math.round(Math.sin((2 * Math.PI * frequencyHz * (start + i)) / sampleRate) * 10000)
            view.setInt16(i * 2, sample, true)
        }
        chunks.push(bytes)
    }
    return chunks
}

/** Builds a minimal 24 kHz mono PCM16 WAV file for Chromium's fake audio capture device. */
export function buildSyntheticWav({ durationMs = 1000, frequencyHz = 440 } = {}) {
    const pcm = Buffer.concat(generateSyntheticPcmChunks({ durationMs, chunkMs: durationMs, frequencyHz }))
    const header = Buffer.alloc(44)
    header.write('RIFF', 0)
    header.writeUInt32LE(36 + pcm.length, 4)
    header.write('WAVE', 8)
    header.write('fmt ', 12)
    header.writeUInt32LE(16, 16)
    header.writeUInt16LE(1, 20)
    header.writeUInt16LE(1, 22)
    header.writeUInt32LE(sampleRate, 24)
    header.writeUInt32LE(sampleRate * 2, 28)
    header.writeUInt16LE(2, 32)
    header.writeUInt16LE(16, 34)
    header.write('data', 36)
    header.writeUInt32LE(pcm.length, 40)
    return Buffer.concat([header, pcm])
}

/** Builds a valid binary avatar frame matching contracts/voice (`DRVF\x00\x01\xFA\xCE`). */
export function buildSyntheticAvatarFrame({ answer = 1n, audioMs = 120 } = {}) {
    const jpeg = Uint8Array.from([0xff, 0xd8, 0xff, 0xd9])
    const frame = new Uint8Array(13 + 8 + 4 + jpeg.length)
    frame.set([0x44, 0x52, 0x56, 0x46, 0x00, 0x01, 0xfa, 0xce], 0)
    frame[8] = 0x03
    const view = new DataView(frame.buffer)
    view.setInt32(9, jpeg.length, true)
    view.setBigInt64(13, answer, true)
    view.setInt32(21, audioMs, true)
    frame.set(jpeg, 25)
    return frame
}

function hasNonZeroSample(bytes) {
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
    for (let i = 0; i + 1 < bytes.byteLength; i += 2) {
        if (view.getInt16(i, true) !== 0) return true
    }
    return false
}

function waitForNextSocket(fixture, timeoutMs = 10000) {
    return new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error('Timed out waiting for WebSocket call connection')), timeoutMs)
        fixture.state.socketWaiters.push((session) => {
            clearTimeout(timer)
            resolve(session)
        })
    })
}

async function waitUntil(predicate, timeoutMs, label) {
    const deadline = Date.now() + timeoutMs
    while (Date.now() < deadline) {
        if (predicate()) return
        await new Promise((resolve) => setTimeout(resolve, 25))
    }
    throw new Error(`Timed out waiting for ${label}`)
}

function sessionBody(fixture) {
    return {
        userId: fixture.userId,
        email: sampleEmail,
        displayName: sampleName,
        sessionOnly: false,
        spaces: [{ id: fixture.spaceId, kind: 'team', name: sampleSpace, slug: 'sample-voice-1848', role: 'owner' }],
    }
}

function threadBody(fixture) {
    return {
        id: fixture.threadId,
        botId: fixture.botId,
        isMain: true,
        isShared: false,
        lastActivityAt: '2026-12-19T11:00:00Z',
        title: sampleBot,
    }
}

function requireAntiforgery(request, fixture) {
    if (request.headers['x-xsrf-token'] !== fixture.antiforgery) {
        const error = new Error('The request token is missing.')
        error.status = 400
        throw error
    }
}

function readSessionCookie(header) {
    let session
    for (const part of String(header ?? '').split(';')) {
        const trimmed = part.trim()
        const eq = trimmed.indexOf('=')
        if (eq > 0 && trimmed.slice(0, eq) === 'Session') session = trimmed.slice(eq + 1)
    }
    return session
}

function readJson(request) {
    return new Promise((resolve, reject) => {
        const chunks = []
        request.on('data', (chunk) => chunks.push(chunk))
        request.on('end', () => {
            const text = Buffer.concat(chunks).toString('utf8')
            resolve(text ? JSON.parse(text) : undefined)
        })
        request.on('error', reject)
    })
}

function json(response, status, body) {
    response.writeHead(status, { 'Content-Type': 'application/json' })
    response.end(JSON.stringify(body))
}
