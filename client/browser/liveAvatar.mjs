// Opt-in Chromium proof using the shipping browser entry and a loopback call.
import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import path from 'node:path'
import {
    buildSyntheticAvatarFrame, createObservedPage, generateSyntheticPcmChunks, readProbe, runVoiceSample,
    sampleBot, signInAndOpenChat, waitForAllAudioReleased, waitForNextSocket, waitUntil,
} from './voice.mjs'

const art = JSON.parse(await fs.readFile(new URL('../assets/characters.json', import.meta.url), 'utf8'))
const screenshots = process.env.DROVER_AVATAR_SCREENSHOTS

await runVoiceSample(async (browser, origin, password, fixture, summary) => {
    fixture.state.videoAvailable = true
    for (const width of [360, 1280]) {
        for (const colorScheme of ['dark', 'light']) {
            const viewport = { width, height: width === 360 ? 720 : 800 }
            const context = await browser.newContext({ viewport, colorScheme, reducedMotion: 'no-preference' })
            try {
                await context.grantPermissions(['microphone'], { origin })
                await verify(context, origin, password, fixture, viewport, colorScheme)
                summary.push(`${width}px ${colorScheme}: live JPEG, captions, stall, recovery, audio fallback and reduced motion`)
            } finally {
                await context.close()
            }
        }
    }
})

// Encode bundled character artwork in Chromium and send it over the loopback socket.
async function samplePicture(page, source, background) {
    const value = await page.evaluate(async ({ source, background }) => {
        const image = new Image()
        image.src = source
        await image.decode()
        const canvas = document.createElement('canvas')
        canvas.width = 320
        canvas.height = 360
        const paint = canvas.getContext('2d')
        paint.fillStyle = background
        paint.fillRect(0, 0, canvas.width, canvas.height)
        const height = image.height * 240 / image.width
        paint.drawImage(image, 40, (360 - height) / 2, 240, height)
        return canvas.toDataURL('image/jpeg').split(',')[1]
    }, { source, background })
    return Buffer.from(value, 'base64')
}

async function verify(context, origin, password, fixture, viewport, mode) {
    fixture.resetCounters()
    const { page, failures } = await createObservedPage(context, origin)
    page.setDefaultTimeout(8000)
    const button = name => page.getByRole('button', { name, exact: true })
    const word = text => page.getByText(text, { exact: true }).waitFor()
    const canvas = page.getByRole('img', { name: 'Live avatar', exact: true })
    const dial = button(`Call ${sampleBot}`)
    const show = button('Show live avatar')
    const hide = button('Hide live avatar')
    const snapshot = async state => {
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
        const controls = ['Minimize call', 'Hang up', 'Mute', 'Hide captions']
        if (state !== 'reduced') controls.push(await show.count() ? 'Show live avatar' : 'Hide live avatar')
        for (const name of controls) {
            const box = await button(name).boundingBox()
            assert.ok(box && box.width >= 44 && box.height >= 44 && box.x >= 0 && box.y >= 0 &&
                box.x + box.width <= viewport.width && box.y + box.height <= viewport.height, name)
        }
        if (screenshots) {
            await page.screenshot({ path: path.join(screenshots, `${viewport.width}-${mode}-${state}.png`) })
        }
    }
    await signInAndOpenChat(page, origin, password)
    const first = await samplePicture(page, art[1].Full, '#364563')
    const second = await samplePicture(page, art[1].Talking, '#697d93')
    const connection = waitForNextSocket(fixture)
    await dial.press('Enter')
    const socket = await connection
    assert.equal(socket.query, 'vf=bin&va=1')
    await word('Connecting…')
    socket.sendText({ type: 'ready', model: 'sample-voice-1848', voice: 'sample-voice' })
    await word('Listening')
    await word('Audio only')
    await show.waitFor()
    await snapshot('audio')
    assert.equal(socket.textFrames.some(frame => frame.type === 'video_on'), false)
    const sent = (type, count) => waitUntil(
        () => socket.textFrames.filter(frame => frame.type === type).length === count, 5000, type,
    )
    const picture = async jpeg => {
        socket.sendBinary(buildSyntheticAvatarFrame({ jpeg, audioMs: 0 }))
        await word('Live avatar')
        await canvas.waitFor()
        assert.deepEqual(await canvas.evaluate(node => [node.width, node.height, getComputedStyle(node).objectFit]),
            [320, 360, 'contain'])
    }
    const pixel = () => canvas.evaluate(node => node.getContext('2d').getImageData(0, 0, 1, 1).data[0])
    await show.click()
    await sent('video_on', 1)
    await word('Starting live avatar…')
    await snapshot('loading')
    await picture(first)
    const initial = await pixel()
    assert.ok(initial > 0)
    await snapshot('live')
    await button('Minimize call').press('Space')
    await button('Expand call').waitFor()
    assert.equal(await page.locator('canvas').count(), 0)
    await button('Expand call').click()
    await canvas.waitFor()
    assert.equal(await pixel(), initial)

    socket.sendText({ type: 'person_said', text: 'Where should we meet for the sample observing night?' })
    const answer = [
        'Meet by the map of the night sky inside the visitor center.',
        'We can pick up red lights there and take the paved trail to the overlook.',
        'If the clouds roll in, the club has a room reserved for a talk about finding the summer constellations.',
        'Anyone arriving late can check the noticeboard at the front desk for our location.',
    ].join(' ')
    socket.sendText({ type: 'bot_saying', text: answer })
    for (const chunk of generateSyntheticPcmChunks({ durationMs: 1500 })) socket.sendBinary(chunk)
    await picture(second)
    await page.waitForFunction(value => {
        const node = document.querySelector('canvas')
        return node && node.getContext('2d').getImageData(0, 0, 1, 1).data[0] > value
    }, initial)
    await word('Speaking')
    await word(`${sampleBot}: ${answer}`)
    await snapshot('captions')
    await button('Hide captions').click()
    await button('Show captions').press('Enter')
    socket.sendText({ type: 'person_started' })
    await sent('interrupt', 1)
    await word('Listening')
    socket.sendText({ type: 'avatar_stalled' })
    await word('Avatar paused. You can keep talking.')
    assert.equal(await canvas.count(), 0)
    await snapshot('paused')
    await picture(first)
    await sent('avatar_ack', 3)
    await snapshot('recovered')

    // A JPEG header with dimensions but no scan reaches the browser decoder.
    const scan = first.indexOf(Buffer.from([0xff, 0xda]))
    assert.ok(scan > 0)
    socket.sendBinary(buildSyntheticAvatarFrame({ jpeg: first.subarray(0, scan), audioMs: 0 }))
    await word('Can’t display the avatar. Audio continues.')
    assert.equal(await canvas.count(), 0)
    await snapshot('decode-error')
    await picture(second)
    await sent('avatar_ack', 5)
    socket.sendText({ type: 'avatar_unavailable' })
    await word('The live avatar is unavailable. You can keep talking.')
    await snapshot('unavailable')
    assert.equal(await canvas.count(), 0)
    const captured = socket.binaryFrames.length
    await waitUntil(() => socket.binaryFrames.length > captured, 5000, 'audio during fallback')

    await show.press('Space')
    await sent('video_on', 2)
    await picture(second)
    await hide.click()
    await sent('video_off', 1)
    await word('Audio only')
    assert.equal(await canvas.count(), 0)
    await show.click()
    await sent('video_on', 3)
    await picture(first)
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await sent('video_off', 2)
    await word('Audio only')
    assert.equal(await show.count() + await hide.count() + await canvas.count(), 0)
    await snapshot('reduced')
    await button('Hang up').press('Enter')
    await socket.closed
    await dial.waitFor()
    await waitForAllAudioReleased(page)
    const probe = await readProbe(page)
    assert.deepEqual(probe.getUserMediaCalls.map(call => Object.keys(call.constraints)), [['audio']])
    assert.deepEqual(probe.cspViolations, [])
    assert.deepEqual(failures, [])
}
