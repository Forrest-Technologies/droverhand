// The models a memory service uses, as the server owner chooses them. Part of the memory check, and runs alone after
// npm run browser. Set DROVER_MEMORY_SHOTS to a directory to capture every state.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { memoryHost } from './memoryHost.mjs'
import { chromiumPath, loadPlaywright } from './playwright.mjs'
import { everySize } from './skillHost.mjs'

const privacy = 'Text of private conversations from every space on this server goes to the provider of the models you choose here.'
const long = 'sample-provider/embedding-model-with-a-long-name-' + 'x'.repeat(60)

export async function checkMemoryModels(browser, out) {
    await everySize(browser, choosing, out)
    await everySize(browser, someoneElse, out)
    await everySize(browser, spent, out)
}

async function choosing(page, size) {
    const connection = { id: randomUUID(), name: 'Sample connection', status: 'ready', kind: 'openai_compatible', hasKey: true }
    const state = { listening: false, chat: null, embedding: null }
    const sent = []
    let refuse = [{ title: 'This connection cannot be used now. Check it first.' }, 400]
    let down = true
    const host = await memoryHost(page, size, ({ endpoint }) => {
        if (endpoint === '/model-connections') return [[connection,
            { ...connection, id: randomUUID(), name: 'Sample plan', kind: 'openai_signin', signIn: { status: 'active' } }]]
        if (endpoint.startsWith('/model-connections/')) return [[]]
    })
    const { origin, space, errors, button, text, field, act, key, capture } = host
    await page.route('**/api/memory-models**', route => {
        const request = route.request()
        const use = new URL(request.url()).pathname.split('/')[3]
        if (request.method() === 'GET') {
            if (!down) return route.fulfill({ json: state })
            return route.fulfill({ status: 503, json: { title: 'The server is busy. Try again in a moment.' } })
        }
        if (request.method() === 'DELETE') {
            state[use] = { ...state[use], connectionId: null, connectionName: null, ready: false }
            return route.fulfill({ status: 204 })
        }
        const body = request.postDataJSON()
        sent.push({ use, ...body })
        if (refuse) {
            const [json, status] = refuse
            refuse = undefined
            return route.fulfill({ json, status })
        }
        state[use] = {
            spaceId: body.spaceId, spaceName: space.name, connectionId: body.connectionId, connectionName: connection.name,
            model: body.model, dimensions: use === 'embedding' ? 1536 : null, ready: true,
        }
        return route.fulfill({ json: state })
    })
    const type = async model => {
        await act('Model, none chosen')
        await field('Model ID').fill(model)
        await act('Use this model')
    }
    try {
        await page.goto(origin + '/settings')
        await button('Memory models').scrollIntoViewIfNeeded()
        await key('Memory models')
        await page.getByRole('alert').getByText('The server is busy. Try again in a moment.').waitFor()
        await capture('memory-models-failed')
        down = false
        await key('Try again')

        // With nothing chosen the page says where text goes and what is missing.
        await text(privacy).waitFor()
        await text('No chat model is chosen. The memory service cannot learn anything new until you choose one.').waitFor()
        await text('No embedding model is chosen. The memory service cannot store or find anything until you choose one.').waitFor()
        await page.getByText(/^This server has no address for a memory service yet/).waitFor()
        await capture('memory-models-missing')

        // A refusal keeps what was typed. A plan sign-in is not offered.
        await key('Choose chat model')
        await text(privacy).waitFor()
        await button('Model connection, Sample connection').waitFor()
        assert.equal(await page.getByText('Sample plan').count(), 0)
        assert.ok(await button('Save model').isDisabled())
        await act('Model connection, Sample connection')
        await type('sample-chat')
        await capture('memory-models-choosing')
        await key('Save model')
        await page.getByRole('alert').getByText('This connection cannot be used now. Check it first.').waitFor()
        await capture('memory-models-refused')
        await act('Save model')
        await text('sample-chat').waitFor()
        await text(`Sample connection in ${space.name}`).waitFor()

        // Another embedding model is asked about first, and only the second request agrees to it.
        state.listening = true
        refuse = [{ title: 'Memory now uses sample-old. Confirm to change it.' }, 409]
        await act('Choose embedding model')
        await act('Model connection, Sample connection')
        await type(long)
        await act('Save model')
        await text('Memory now uses sample-old. Confirm to change it.').waitFor()
        await capture('memory-models-confirm')
        await key('Change model')
        await text('Vector size 1536').waitFor()
        await capture('memory-models-chosen')
        const embedding = { use: 'embedding', spaceId: space.id, connectionId: connection.id, model: long }
        assert.deepEqual(sent.slice(-2), [{ ...embedding, confirm: false }, { ...embedding, confirm: true }])
        assert.equal(await page.getByText(/^This server has no address/).count(), 0)

        await act('Turn off chat model')
        await text('Turn off the chat model?').waitFor()
        await act('Cancel')
        await key('Turn off chat model')
        await key('Turn off')
        await text('It is turned off or its connection was removed. Choose a model to use memory again.').waitFor()
        assert.equal(await button('Turn off chat model').count(), 0)
        await capture('memory-models-off')
        await page.keyboard.press('Escape')
        await button('Close memory models').waitFor({ state: 'detached' })
        await page.waitForURL(origin + '/settings')
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
    }
}

async function someoneElse(page, size) {
    const host = await memoryHost(page, size, () => undefined)
    const { origin, errors, button, capture } = host
    await page.route('**/api/memory-models', route => route.fulfill({ status: 404 }))
    try {
        const asked = page.waitForResponse('**/api/memory-models')
        await page.goto(origin + '/settings')
        await asked
        await button('Status').waitFor()
        assert.equal(await button('Memory models').count(), 0)
        await page.goto(origin + '/settings/memory-models')
        await page.getByText(/^Only the owner of this server can choose the models for memory/).waitFor()
        assert.equal(await button('Try again').count(), 0)
        await capture('memory-models-not-yours')
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
    }
}

// What memory cost is a line of its own in Usage, also when no bot used a model.
async function spent(page, size) {
    const figure = { cost: 0.42, inputTokens: 51200, outputTokens: 840, leavesOutUnpriced: false, uncountedCurrencies: null }
    let crew = []
    const host = await memoryHost(page, size, ({ endpoint }) => {
        if (endpoint === '/usage') return [{ period: '7d', since: '2026-12-15T00:00:00Z', currency: 'USD', crew, memory: figure }]
    })
    const { origin, bot, errors, text, act, capture } = host
    try {
        await page.goto(origin + '/settings/usage')
        await text('USD 0.42').waitFor()
        await text('51,200 tokens in, 840 out').waitFor()
        assert.equal(await text('No model calls in this period.').count(), 0)
        await capture('usage-memory-alone')
        crew = [{ botId: bot.id, botName: bot.name, model: bot.model, own: { ...figure, cost: 1.5 }, withBeneath: null,
            children: [], isRemoved: false }]
        await act('Refresh usage')
        await text('USD 1.50').waitFor()
        await text('USD 0.42').waitFor()
        await capture('usage-memory')
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
    }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
    const { chromium } = await loadPlaywright()
    const browser = await chromium.launch({ executablePath: await chromiumPath(), headless: true })
    try {
        await checkMemoryModels(browser, process.env.DROVER_MEMORY_BUILD)
        console.log('Memory models check passed.')
    } finally {
        await browser.close()
    }
}
