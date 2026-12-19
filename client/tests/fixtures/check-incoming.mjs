import assert from 'node:assert/strict'

// Run in an isolated touch-enabled page with the labeled offline Editor fixture.
export async function checkIncoming(page, mount, inspect) {
    const button = (name) => page.getByRole('button', { name, exact: typeof name === 'string' })
    const absent = async (name) => assert.equal(await button(name).count(), 0, String(name))
    const text = (value) => page.getByText(value).first().waitFor()
    const call = /^Scheduled and incoming work, Review the weather alert/
    const starts = /^What starts it,/
    const prompt = page.getByRole('textbox', { name: 'What should the bot do?' })
    const sample = page.getByText(/^sample-\d+/)
    const open = async (props) => {
        await mount(props)
        await button('Edit Scout').tap()
        await button(/^Routines,/).press('Enter')
        await button('Add routine').waitFor()
    }
    await page.evaluate(() => {
        Object.defineProperty(navigator, 'clipboard', {
            configurable: true,
            value: {
                writeText: async () => {
                    throw new Error('Sample clipboard unavailable.')
                },
            },
        })
    })
    try {
        await open({ empty: true, failAutomation: true, calls: 'failure' })
        await button('Add routine').tap()
        await text('Sample call settings unavailable.')
        await absent(starts)
        await button('Try again').tap()
        await button(starts).tap()
        await button('Choose what starts it, When called from another system').press('Enter')
        await absent(/^When,/)
        await prompt.fill('Check the new weather warning for the observatory. '.repeat(12))
        await button('Where to reply, Same conversation').tap()
        await absent(/Choose where to reply, Daily review/)
        await button('Choose where to reply, Only when needed').tap()
        await button('Cancel edit').press('Enter')
        await button('Keep editing').tap()
        await inspect('draft')
        await button('Review routine').tap()
        await button('Create routine').press('Enter')
        await page.getByRole('alert').waitFor()
        await button('Cancel').tap()
        assert.ok((await prompt.inputValue()).startsWith('Check the new weather'))
        await button('Review routine').press('Enter')
        await button('Create routine').tap()
        await sample.waitFor()
        await inspect('reveal')
        await button('Copy secret').press('Enter')
        await text(/Couldn’t copy/)
        await page.keyboard.press('Escape')
        await button('Back to secret').tap()
        await sample.waitFor()
        await button('Close').tap()
        await button('Discard secret').press('Enter')
        await sample.waitFor({ state: 'detached' })
        await button(/^Scheduled and incoming work, Check the new weather.*Off — Incoming call/).waitFor()
        await button('Replace secret').tap()
        await button('Cancel').press('Enter')
        await absent('Copy secret')
        await button('Replace secret').press('Enter')
        await button('Confirm replacement').tap()
        await sample.waitFor()
        await page.evaluate(() => {
            navigator.clipboard.writeText = async (value) => {
                if (!/^sample-\d+/.test(value) && !value.startsWith('https://observatory.example/api/calls/'))
                    throw new Error('Unexpected sample.')
            }
        })
        await button('Copy address').tap()
        await text('Address copied.')
        await button('Copy secret').tap()
        await text('Secret copied.')
        await button('Copy address').press('Enter')
        await button('Close').press('Enter')
        await button('Back to secret').tap()
        await button('Copy secret').press('Enter')
        await text('Secret copied.')
        await button('Close').press('Enter')
        await sample.waitFor({ state: 'detached' })
        await button('Reload routines').tap()
        await button('Edit routine').waitFor()
        await absent('Copy secret')
        await inspect('saved')
        await button('Add routine').tap()
        await button(starts).tap()
        await button('Choose what starts it, When called from another system').tap()
        await button('Cancel edit').tap()
        await button('Discard draft').press('Enter')
        await button('Add routine').waitFor()

        for (const calls of ['loading', 'off', 'other', 'signed', 'noSecret']) {
            await open({ calls, failAutomation: calls === 'signed' })
            if (calls === 'loading' || calls === 'off') {
                await button('Add routine').tap()
                await text(calls === 'loading' ? /Loading choices/ : /turned off on this server/)
                await absent(starts)
                await button('When, Every day').waitFor()
                await inspect(calls)
                await button('Cancel edit').tap()
            }
            await button(call).tap()
            if (calls === 'signed' || calls === 'noSecret') {
                await button('Replace secret').tap()
                await button('Confirm replacement').press('Enter')
                if (calls === 'signed') {
                    await page.getByRole('alert').waitFor()
                    await inspect('failure')
                    await button('Confirm replacement').tap()
                    await text(/Save this signing secret/)
                    await page.keyboard.press('Escape')
                    await button('Discard secret').tap()
                } else {
                    await text(/secret was unavailable/)
                    await absent('Copy secret')
                }
            } else {
                await button('Run once').waitFor()
                await absent('Replace secret')
            }
        }
    } finally {
        await page.evaluate(() => {
            delete navigator.clipboard
        })
    }
}
