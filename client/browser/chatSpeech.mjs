// Opt in with node browser/run.mjs --speech. Only the loopback sample and Chromium's fake input.
import { reloadScreen } from './playwright.mjs'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { mkdir } from 'node:fs/promises'
import { buildSyntheticWav, generateSyntheticPcmChunks } from './voice.mjs'

export async function checkChatSpeech(page, origin) {
    page.setDefaultTimeout(6000)
    const output = process.env.DROVER_SPEECH_SCREENSHOTS
    if (output) await mkdir(output, { recursive: true })
    const button = (name) => page.getByRole('button', { name, exact: true })
    const text = (name) => page.getByText(name, { exact: true })
    const composer = page.getByTestId('chat-composer')
    const key = randomUUID()
    const source = {
        connectionId: randomUUID(),
        connectionName: 'Sample studio',
        model: 'sample-reader-'.repeat(10),
        isServer: false,
        isPrivateAddress: true,
    }
    const automatic = { sources: [source], selected: { ...source, automatic: true } }
    const empty = { sources: [] }
    const limits = { maxRecordingBytes: 1000000, maxReadAloudCharacters: 1000, maxCallMinutes: 15 }
    let options = { listen: automatic, speak: automatic, live: automatic, limits }
    const ids = [randomUUID(), randomUUID()]
    let transcriptions = 0,
        sends = 0,
        saves = 0,
        deletes = 0,
        keyWrites = 0,
        avatarReads = 0
    let problem = '',
        member = false
    let transcript = Promise.withResolvers()
    const loading = Promise.withResolvers()
    const played = []
    const avatars = {
        simli: { available: true, connected: false },
        'talking-avatar': { available: true, connected: false },
    }
    await page.context().grantPermissions(['microphone'], { origin })
    await page.addInitScript(() => {
        window.opens = 0
        window.streams = []
        window.starts = 0
        const media = navigator.mediaDevices
        const get = media.getUserMedia.bind(media)
        media.getUserMedia = async (...args) => {
            window.opens++
            if (window.refusal) throw new DOMException('Sample', window.refusal)
            const stream = await get(...args)
            window.streams.push(stream)
            return stream
        }
        const start = AudioBufferSourceNode.prototype.start
        AudioBufferSourceNode.prototype.start = function (...args) {
            window.starts++
            return start.apply(this, args)
        }
    })
    await page.route('**/api/session', async (route) => {
        const session = await (await route.fetch()).json()
        if (member) session.spaces[0].role = 'member'
        await route.fulfill({ json: session })
    })
    await page.route('**/messages/page**', async (route) => {
        const [message] = (await (await route.fetch()).json()).messages
        const messages = ids.map((id, index) => ({
            ...message,
            id,
            position: index + 1,
            parts: [{ kind: 'text', text: 'Sample reply ' + (index + 1) }],
        }))
        await route.fulfill({ json: { messages, hasEarlier: false } })
    })
    await page.route('**/messages', (route) => {
        sends++
        return route.abort()
    })
    await page.route('**/voice/**', async (route) => {
        const req = route.request()
        const path = new URL(req.url()).pathname.split('/voice/')[1]
        const reply = (json, status = 200) => route.fulfill({ status, json })
        if (req.method() !== 'GET') assert.ok(req.headers()['x-xsrf-token'])
        if (path === 'options') {
            if (problem === 'options') {
                await loading.promise
                return reply({ title: 'Sample voice service unavailable.' }, 502)
            }
            return reply(options)
        }
        if (path === 'voices') return reply([{ id: 'warm', name: 'Warm' }])
        if (path === 'transcribe') {
            transcriptions++
            assert.match(req.headers()['content-type'], /^audio\/webm/)
            assert.ok(req.postDataBuffer().length > 0)
            if (problem === 'transcribe') return reply({ title: key }, 502)
            await transcript.promise
            return reply({ text: 'Sample dictation' })
        }
        if (path === 'speak' || path === 'live-sample') {
            played.push(req.postData() && req.postDataJSON())
            if (problem === 'play') return reply({ title: key }, 502)
            if (problem === 'quota') return reply({ title: key }, 402)
            if (path === 'live-sample') {
                return route.fulfill({
                    contentType: 'audio/pcm',
                    body: Buffer.concat(generateSyntheticPcmChunks()),
                })
            }
            return route.fulfill({ contentType: 'audio/wav', body: buildSyntheticWav({ durationMs: 5000 }) })
        }
        if (path === 'settings') {
            saves++
            const body = req.postDataJSON()
            assert.equal(body.live, null)
            assert.equal(body.listen, null)
            options.speak = body.speak
                ? { sources: [source], selected: { ...source, ...body.speak, automatic: false } }
                : automatic
            return reply(options)
        }
        const avatar = avatars[path.split('/')[0]]
        assert.ok(avatar)
        if (req.method() === 'GET') avatarReads++
        if (req.method() === 'PUT') {
            assert.ok(req.postDataJSON().apiKey === key)
            if (++keyWrites === 1) return reply({ title: key }, 400)
            avatar.connected = true
        }
        if (req.method() === 'DELETE') {
            deletes++
            avatar.connected = false
        }
        return reply(avatar)
    })
    async function inspect(name) {
        for (const width of [360, 1280]) {
            await page.setViewportSize({ width, height: 800 })
            for (const colorScheme of ['light', 'dark']) {
                await page.emulateMedia({ colorScheme })
                await page.evaluate(
                    () =>
                        new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
                )
                assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
                assert.ok(!(await page.locator('body').innerText()).includes(key))
                for (const control of await page
                    .getByRole('button', {
                        name: /^(Record a message|Discard recording|Stop recording|Read aloud|Stop reading|Play a sample|Stop sample)$/,
                    })
                    .all()) {
                    const box = await control.boundingBox()
                    assert.ok(box.width >= 44 && box.height >= 44, JSON.stringify(box))
                    assert.equal(
                        await control.getAttribute('title'),
                        await control.getAttribute('aria-label'),
                    )
                }
                if (output) await page.screenshot({ path: `${output}/${name}-${width}-${colorScheme}.png` })
            }
        }
    }
    const background = () =>
        page.evaluate(() => {
            Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'hidden' })
            document.dispatchEvent(new Event('visibilitychange'))
            delete document.visibilityState
            document.dispatchEvent(new Event('visibilitychange'))
        })
    const record = button('Record a message')
    const stop = button('Stop recording')
    const discard = button('Discard recording')
    const read = button('Read aloud')
    const play = button('Play a sample')
    const voice = async () => {
        await button('Settings').click()
        await button('Voice').press('Enter')
    }
    await reloadScreen(page, origin, '/chats')
    await record.waitFor()
    assert.equal(await page.evaluate(() => window.opens), 0)
    assert.equal(await record.getAttribute('title'), 'Record a message')
    await inspect('idle')
    await composer.fill('Before')
    await record.press('Enter')
    await stop.waitFor()
    await inspect('recording')
    await discard.click()
    await record.click()
    await stop.waitFor()
    await background()
    await record.waitFor()
    assert.ok(await page.evaluate(() => window.streams.every((stream) => !stream.active)))
    assert.equal(transcriptions, 0)
    await page.setViewportSize({ width: 360, height: 800 })
    await record.click()
    await stop.waitFor()
    await composer.fill('Edited')
    await page.waitForTimeout(300)
    await stop.press('Space')
    await text('Writing it down…').waitFor()
    await inspect('writing')
    transcript.resolve()
    await page.waitForFunction(
        () => document.querySelector('[data-testid=chat-composer]').value === 'Edited Sample dictation',
    )
    await composer.fill('Revised')
    assert.equal(sends, 0)
    assert.equal(transcriptions, 1)
    await read.first().press('Space')
    await page.waitForFunction(() => window.starts === 1)
    await read.click()
    await page.waitForFunction(() => window.starts === 2)
    assert.deepEqual(
        played,
        ids.map((messageId) => ({ messageId, format: 'mp3' })),
    )
    await button('Stop reading').press('Enter')
    for (const [refusal, message] of [
        ['NotAllowedError', /Allow microphone/],
        ['NotFoundError', /Connect a microphone/],
    ]) {
        await page.evaluate((value) => {
            window.refusal = value
        }, refusal)
        await record.click()
        await page.getByText(message).waitFor()
        await inspect(refusal)
    }
    await page.evaluate(() => {
        window.refusal = null
    })
    problem = 'play'
    await read.first().click()
    await page.getByText(/The speech service couldn’t provide audio/).waitFor()
    await inspect('play-failure')
    problem = 'transcribe'
    await record.click()
    await stop.waitFor()
    await page.waitForTimeout(300)
    await stop.click()
    await page.getByText(/Couldn’t transcribe/).waitFor()
    await inspect('transcription-failure')
    problem = ''
    await record.click()
    await stop.waitFor()
    await page.evaluate(() => window.dispatchEvent(new Event('pagehide')))
    await record.waitFor()
    assert.ok(await page.evaluate(() => window.streams.every((stream) => !stream.active)))
    assert.equal(transcriptions, 2)
    transcript = Promise.withResolvers()
    const uploading = page.waitForRequest('**/voice/transcribe')
    await record.click()
    await stop.waitFor()
    await page.waitForTimeout(300)
    await stop.click()
    await text('Writing it down…').waitFor()
    await uploading
    problem = 'options'
    await voice()
    transcript.resolve()
    await text('Loading choices…').first().waitFor()
    await inspect('loading')
    loading.resolve()
    await button('Try again').waitFor()
    await inspect('load-failure')
    problem = ''
    await button('Try again').press('Enter')
    await button('Change read aloud model').waitFor()
    await inspect('automatic')
    await button('Change read aloud model').click()
    await page.getByRole('button', { name: /Speech model, Sample studio/ }).press('Space')
    await text('On your network').first().waitFor()
    await button('Voice, Warm').click()
    problem = 'quota'
    await play.click()
    await page.getByText(/This speech connection has reached its quota/).waitFor()
    await inspect('sample-quota')
    problem = ''
    await play.press('Enter')
    await page.waitForFunction(() => window.starts === 3)
    assert.equal(await page.getByText(/has reached its quota/).count(), 0)
    assert.equal(played.at(-1).voice, 'warm')
    assert.equal(played.at(-1).connectionId, source.connectionId)
    await button('Stop sample').click()
    await inspect('choice')
    await button('Save').click()
    await button('Change read aloud model').waitFor()
    await text('warm').waitFor()
    assert.equal(saves, 1)
    await play.last().click()
    await page.waitForFunction(() => window.starts === 4)
    await button('Stop sample').press('Space')
    await button('Advanced').click()
    await inspect('chosen')
    await button('Change read aloud model').click()
    await button('Speech model, Automatic').click()
    options.speak.selected.voice = 'changed'
    await button('Save').click()
    await page.getByText(/The space voice changed/).waitFor()
    assert.equal(saves, 1)
    await page.setViewportSize({ width: 360, height: 800 })
    await button('Add Simli key').press('Enter')
    const field = page.getByLabel('Simli API key')
    assert.equal(await field.getAttribute('type'), 'password')
    await field.fill(key)
    await field.press('Enter')
    await page.getByText(/Couldn’t save the key/).waitFor()
    assert.equal(await field.inputValue(), '')
    await inspect('key-failure')
    await field.fill(key)
    await button('Save key').click()
    await button('Replace Simli key').click()
    await field.fill(key)
    await button('Save key').press('Enter')
    await button('Remove Simli key').click()
    await button('Cancel').click()
    assert.equal(deletes, 0)
    await button('Remove Simli key').click()
    await button('Confirm removal').press('Enter')
    await button('Add Simli key').waitFor()
    assert.equal(deletes, 1)
    await button('Add Talking Avatar key').click()
    await page.getByLabel('Talking Avatar API key').fill(key)
    await background()
    await button('Add Talking Avatar key').click()
    await page.getByLabel('Talking Avatar API key').fill(key)
    avatars['talking-avatar'].connected = true
    await button('Save key').click()
    await page.getByText(/The service changed/).waitFor()
    assert.equal(keyWrites, 3)
    await button('Replace Talking Avatar key').click()
    await page.getByLabel('Talking Avatar API key').fill(key)
    await button('Save key').click()
    await button('Replace Talking Avatar key').waitFor()
    assert.equal(keyWrites, 4)
    assert.ok(!(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).includes(key))
    await button('Close').click()
    await button('Chats').click()
    await record.waitFor()
    assert.equal(await composer.inputValue(), 'Revised')
    await page.evaluate(() => {
        window.MediaRecorder = undefined
    })
    await record.click()
    await page.getByText(/Recording is unavailable/).waitFor()
    await inspect('unsupported')
    options.limits = { ...limits, maxRecordingBytes: 12 }
    await reloadScreen(page, origin, '/chats')
    await record.click()
    await stop.waitFor()
    await page.waitForTimeout(300)
    if (await stop.isVisible()) await stop.click()
    await page.getByText(/12 bytes/).waitFor()
    assert.equal(transcriptions, 3)
    await inspect('limit')
    options.limits = limits
    const before = avatarReads
    member = true
    await reloadScreen(page, origin, '/chats')
    await record.waitFor()
    await voice()
    await play.first().waitFor()
    assert.equal(await button('Change read aloud model').count(), 0)
    assert.equal(avatarReads, before)
    options = { listen: empty, speak: empty, live: empty, limits }
    await button('Close').click()
    await button('Chats').click()
    await reloadScreen(page, origin, '/chats')
    await composer.waitFor()
    await voice()
    await text('Voice needs a speech model.').waitFor()
    await inspect('empty')
    await button('Close').click()
    await button('Chats').click()
    await composer.waitFor()
    assert.equal(await record.count(), 0)
    assert.equal(await read.count(), 0)
    assert.equal(sends, 0)
}
