import assert from 'node:assert/strict'

// A fresh page per mount uses sampleCall with record(action, args) and a touch-enabled browser.
export async function checkCall(page, mount, events) {
    const button = (name) => page.getByRole('button', { name, exact: true })
    const word = (text) => page.getByText(text, { exact: true })
    const dial = button('Call Scout')
    const actions = async () => (await events()).map(([name]) => name)
    async function checkIdle() {
        const before = await actions()
        await page.waitForTimeout(650)
        assert.deepEqual(await actions(), before)
    }
    async function open(scenario = '') {
        await mount({ scenario })
        if (page.viewportSize().width < 800) await word('Scout').first().tap()
        await button('Reload conversation').waitFor()
    }
    await page.setViewportSize({ width: 360, height: 750 })
    for (const scenario of ['unsupported', 'unmapped']) {
        await open(scenario)
        await checkIdle()
        assert.equal(await dial.count(), 0)
        assert.deepEqual(await actions(), ['callStatus'])
    }
    await open()
    await dial.waitFor()
    await checkIdle()
    assert.deepEqual(await actions(), ['callStatus'])
    const draft = page.getByLabel('Message Scout', { exact: true })
    await draft.fill('Bring binoculars')
    await dial.press('Enter')
    await word('Connecting…').waitFor()
    await word('Listening').waitFor()
    await button('Mute').press('Space')
    await word('Muted').waitFor()
    await button('Unmute').tap()
    await word('Thinking').waitFor()
    await word('Speaking').waitFor()
    const caption = word('You: Where should we meet?')
    await caption.waitFor()
    await button('Hide captions').tap()
    assert.equal(await caption.count(), 0)
    await button('Show captions').press('Enter')
    await caption.waitFor()
    await button('Turn on video').tap()
    await word('The live avatar is unavailable. You can keep talking.').waitFor()
    await button('Turn off video').press('Space')
    await button('Minimize call').press('Enter')
    assert.equal(await draft.inputValue(), 'Bring binoculars')
    await button('Mute').tap()
    await word('Muted').waitFor()
    await button('Expand call').tap()
    await button('Unmute').press('Space')
    await button('Hang up').press('Enter')
    await dial.waitFor()
    await checkIdle()
    assert.equal(await draft.inputValue(), 'Bring binoculars')
    const commands = (await events()).filter(([name]) => name !== 'callStatus')
    assert.deepEqual(
        commands.map(([name, args]) => [name, args.video ?? args.muted ?? args.on]),
        [
            ['startCall', false],
            ['muteCall', true],
            ['muteCall', false],
            ['videoCall', true],
            ['videoCall', false],
            ['muteCall', true],
            ['muteCall', false],
            ['endCall', undefined],
        ],
    )
    for (const [, args] of await events()) {
        assert.deepEqual([args.account, args.space, args.thread], ['reader', 'space', 'club'])
    }
    for (const scenario of ['permission', 'refused', 'lost', 'offline', 'rejected']) {
        await open(scenario)
        await dial.tap()
        const alert = page.getByRole('alert')
        await alert.waitFor()
        assert.doesNotMatch(await alert.innerText(), /Private diagnostic/)
        await checkIdle()
        assert.equal((await actions()).at(-1), 'endCall')
        if (scenario === 'permission' || scenario === 'refused') {
            await button('Call again').press('Space')
            await word('Listening').waitFor()
            await button('Hang up').tap()
        } else {
            await button('Back to chat').press('Enter')
        }
        await dial.waitFor()
    }
    await open('pending')
    await dial.tap()
    await button('Hang up').tap()
    await page.waitForTimeout(1200)
    await dial.waitFor()
    assert.deepEqual(await actions(), ['callStatus', 'startCall', 'endCall'])

    await open('voice')
    await dial.tap()
    await word('Listening').waitFor()
    assert.equal(await button('Turn on video').count(), 0)
    await button('Hang up').tap()
    await page.setViewportSize({ width: 1280, height: 800 })
    await open()
    await dial.click()
    await button('Turn on video').click()
    await button('Turn off video').waitFor()
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await button('Turn off video').waitFor({ state: 'hidden' })
    await word('The live avatar is unavailable. You can keep talking.').waitFor({ state: 'hidden' })
    assert.equal(await button('Turn on video').count(), 0)
    await button('Crew').click()
    await checkIdle()
    assert.equal((await actions()).at(-1), 'endCall')
    await page.emulateMedia({ reducedMotion: 'no-preference' })
}
