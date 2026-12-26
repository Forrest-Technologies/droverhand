// The model picker where a model is chosen: the bot editor, its screen reader, a conversation, and the Models screen.
// Part of the memory check, so it shares its sample host and its pictures.
import assert from 'node:assert/strict'
import { memoryHost } from './memoryHost.mjs'
import { everySize } from './skillHost.mjs'

export async function checkModelPicker(browser, out) {
    await everySize(browser, inEditor, out)
    await everySize(browser, inConversation, out)
    await everySize(browser, forYourChats, out)
    await everySize(browser, onModels, out)
    await everySize(browser, twoThousand, out)
}

function model(id, name, { price, state = 'available', traits = [], privacyMode = null, ...can } = {}) {
    return {
        model: id, displayName: name, state, lastSeenAt: '2026-12-22T12:00:00Z', traits, privacyMode, operatorSet: [],
        capabilities: { toolCalling: true, streaming: true, structuredOutput: false, vision: false, reasoning: false, webSearch: false,
            reasoningEfforts: [], ...can },
        price: { inputPerMillion: null, outputPerMillion: null, cachedInputPerMillion: null, currency: 'USD', ...price },
    }
}
const sample = [
    model('sample/reader-large', 'Sample reader large', { price: { inputPerMillion: 2.5, outputPerMillion: 10 }, contextSize: 200000,
        vision: true, reasoning: true, privacyMode: 'zero retention' }),
    model('sample/house', 'Sample house', { price: { inputPerMillion: 0.4, outputPerMillion: 1.6 }, contextSize: 128000, traits: ['default'] }),
    model('sample/small-words', 'Sample small', { contextSize: 8192, toolCalling: false }),
    model('sample/retired', 'Sample retired', { state: 'missing' }),
    model('sample-planner', 'Sample planner', { price: { inputPerMillion: 1, outputPerMillion: 3 }, contextSize: 64000 }),
]
const large = 'Sample reader large, USD 2.50 in, USD 10.00 out per million tokens, Holds 200k tokens, Reads images, Calls tools, Reasons, zero retention, sample/reader-large'

const closed = page => page.getByTestId('ModelPickerButton').getByRole('button').first()
const rowsOf = page => page.getByTestId('ModelPickerRow')

async function inEditor(page, size) {
    let models = sample
    let held
    const host = await memoryHost(page, size, async ({ endpoint, method, body }) => {
        if (endpoint.endsWith('/models') && endpoint.startsWith('/model-connections/')) {
            await held?.promise
            return [models]
        }
        if (endpoint === '/models') return [{ models: [], unavailable: [] }]
        // What an edit leaves empty stays as it is.
        if (endpoint === `/bots/${bot.id}/definition` && method === 'PUT')
            Object.assign(bot, Object.fromEntries(Object.entries(body).filter(([, value]) => value !== null)))
    })
    const { origin, bot, errors, narrow, button, text, field, act, key, focused, capture, last } = host
    const search = field('Search models')
    const open = () => page.goto(`${origin}/crew/${bot.id}`).then(() => button(/^Model,/).first().click())
    try {
        // Closed it names the model and the first two facts.
        await open()
        await button('Model, Sample planner, USD 1.00 in, USD 3.00 out per million tokens, Holds 64k tokens').waitFor()
        await capture('picker-closed')

        // By keyboard: open, type, move, choose. The focus goes back to the button.
        await closed(page).press('Enter')
        await search.waitFor()
        await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Search models')
        await button(large).waitFor()
        assert.deepEqual(await rowsOf(page).getByRole('button').evaluateAll(nodes =>
            nodes.map(node => node.getAttribute('aria-label').split(',')[0]).filter(name => !name.includes('favorites'))),
        ['Sample house', 'Sample planner', 'Sample reader large', 'Sample small', 'Sample retired'],
        'the default is first and what is no longer offered is last')
        assert.equal(await text('Chosen').count(), 1)
        assert.ok(await button(/^Sample retired, No longer offered/).isDisabled())
        await text('Cannot call tools').waitFor()
        await text('Price not known').first().waitFor()
        await capture('picker-open')
        await page.keyboard.type('IMAGES reader')
        await page.waitForFunction(() => document.querySelectorAll('[data-testid=ModelPickerRow]').length === 1)
        await capture('picker-searching')
        await search.fill('no such model')
        await text('No model matches “no such model”.').waitFor()
        await capture('picker-no-match')
        await act('Clear the search')
        assert.ok(await focused(search))
        await search.press('ArrowDown')
        assert.ok(await focused(button(/^Sample house/)))
        await page.keyboard.press('ArrowDown')
        assert.ok(await focused(button(/^Sample planner/)))
        await page.keyboard.press('ArrowUp')
        await page.keyboard.press('ArrowUp')
        assert.ok(await focused(search), 'up from the first row is the search again')
        await page.keyboard.press('ArrowDown')
        await page.keyboard.type('large')
        assert.equal(await search.inputValue(), 'large', 'letters typed on a row go on in the search')
        await page.keyboard.press('ArrowDown')
        await page.keyboard.press('Enter')
        await search.waitFor({ state: 'detached' })
        await button(/^Model, Sample reader large, USD 2\.50 in/).waitFor()
        assert.ok(await focused(closed(page)))
        await closed(page).press('Space')
        await search.and(page.locator(':focus')).waitFor()
        await page.keyboard.press('Escape')
        await search.waitFor({ state: 'detached' })
        assert.ok(await focused(closed(page)), 'Escape gives the focus back')
        await act('Save')
        await page.waitForFunction(() => !document.querySelector('[aria-label="Saving…"]'))
        assert.equal(last().body.model, 'sample/reader-large')

        // A model the connection does not list is still the chosen value, and any ID can be typed.
        bot.model = 'my-own/model'
        await open()
        await closed(page).and(button('Model, my-own/model')).waitFor()
        await closed(page).click()
        await button(/^my-own\/model, Not in the list of this connection/).waitFor()
        await capture('picker-unlisted')
        await act('Enter a model ID')
        await text('Enter the model ID your provider expects.').waitFor()
        assert.equal(await field('Model ID').inputValue(), 'my-own/model')
        await capture('picker-typed')
        await field('Model ID').fill('my-own/other')
        await field('Model ID').press('Enter')
        await closed(page).and(button('Model, my-own/other')).waitFor()

        // A connection that lists nothing takes a typed name at once.
        models = []
        await open()
        await closed(page).click()
        await text('This connection does not list its models. Type the name it expects.').waitFor()
        await field('Model ID').and(page.locator(':focus')).waitFor()
        assert.ok(await focused(field('Model ID')))
        await capture('picker-empty')
        await page.keyboard.press('ControlOrMeta+a')
        await page.keyboard.type('my-own/new')
        assert.equal(await field('Model ID').inputValue(), 'my-own/new')
        await page.keyboard.press('Escape')

        // While the provider is asked, the picker says so.
        models = sample
        held = Promise.withResolvers()
        await open()
        await closed(page).click()
        await text('Asking the provider which models it has.').waitFor()
        await button('Enter a model ID').waitFor()
        await capture('picker-loading')
        held.resolve()
        await button(large).waitFor()
        if (narrow) {
            const box = await button(large).boundingBox()
            const name = await button(large).getByText('Sample reader large').boundingBox()
            assert.ok(box.height > 88 && box.x >= 0 && box.x + box.width <= 360, 'five facts wrap inside the screen')
            assert.ok(name.width > 0)
        }
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
    }
}

async function inConversation(page, size) {
    let refuse = ''
    let chosen
    const connection = '11111111-1111-4111-8111-111111111111'
    const host = await memoryHost(page, size, ({ endpoint, method, body }) => {
        if (endpoint === `/model-connections/${connection}/models`) return [sample]
        if (endpoint !== `/threads/${thread.id}/models` && endpoint !== `/threads/${thread.id}/model`) return
        if (method !== 'GET') {
            if (refuse) return [{ title: refuse }, 409]
            chosen = body.model
        }
        return [{
            chosen, chosenConnectionId: chosen && connection, botModel: 'sample-planner', botModelName: 'Sample planner',
            botModelConnectionId: connection, unavailable: [],
            models: sample.slice(0, 2).map(({ model, displayName }) => ({
                name: displayName, model, connectionId: connection, kindName: 'Sample provider', reasoningEfforts: [], webSearch: false,
            })),
        }]
    })
    const { origin, bot, thread, errors, button, text, field, act, capture } = host
    try {
        await page.goto(`${origin}/chats/${thread.id}`)
        await act(/^Chat settings/)
        await button(new RegExp(`^${bot.name}’s own model, Sample planner, USD 1`)).waitFor()
        assert.equal(await rowsOf(page).count(), 3, 'only what the server lets this conversation use')
        assert.match(await rowsOf(page).first().getByRole('button').getAttribute('aria-label'), /own model/)
        await capture('conversation-models')
        await field('Search models').fill('images')
        await page.waitForFunction(() => document.querySelectorAll('[data-testid=ModelPickerRow]').length === 1)
        await act(/^Sample reader large, Sample provider, USD 2\.50/)
        refuse = 'Your space does not allow this model.'
        await act('Apply to this chat')
        await page.getByRole('alert').getByText(refuse).waitFor()
        await field('Search models').fill('')
        assert.equal(await rowsOf(page).filter({ hasText: 'Chosen' }).getByRole('button').getAttribute('aria-label')
            .then(label => label.startsWith(bot.name)), true, 'a refused choice goes back')
        await capture('conversation-refused')
        refuse = ''
        await act(/^Sample reader large, Sample provider/)
        await act('Apply to this chat')
        await text('This chat').waitFor({ state: 'detached' })
        assert.equal(chosen, 'sample/reader-large')
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
    }
}

// The model your chats use, first as the space's setting and then for one chat before its first message.
async function forYourChats(page, size) {
    const connection = '11111111-1111-4111-8111-111111111111'
    const chat = '22222222-2222-4222-8222-222222222222'
    const named = ({ model, displayName }) => ({
        modelConnectionId: connection, model, name: displayName, connectionName: 'Sample connection',
    })
    const planner = named(sample[4])
    const state = { chosen: null, byDefault: null, current: planner }
    let refuse = true
    const made = { id: chat, isMain: false, isShared: false, isYours: true, title: null, lastActivityAt: '2026-12-22T12:00:00Z' }
    const host = await memoryHost(page, size, ({ endpoint, method, body }) => {
        if (endpoint === `/model-connections/${connection}/models`) return [sample]
        if (endpoint === '/models') return [{
            models: sample.filter(item => item.state === 'available').map(({ model, displayName }) => ({
                name: displayName, model, connectionId: connection, provider: 'Sample connection', kindName: 'Sample provider',
                reasoningEfforts: [], webSearch: false, favorite: false,
            })),
            unavailable: [{ connectionId: space.id, name: 'Sample plan', kindName: 'Sample provider', action: 'sign-in',
                problem: 'Sign in to Sample plan before using its models.' }],
        }]
        if (endpoint === '/chats/model') {
            if (method === 'PUT') {
                const row = sample.find(item => item.model === body.model)
                state.chosen = row ? named(row) : null
                state.current = state.chosen ?? state.current
            }
            return [state]
        }
        if (endpoint === '/chats' && method === 'POST') return [{ ...made, botId: space.id }, 201]
        if (endpoint === `/threads/${chat}/model` && refuse) {
            refuse = false
            return [{ title: 'That model is not offered by that connection.' }, 400]
        }
        if (endpoint.startsWith(`/threads/${chat}/model`)) return [{
            chosen: 'sample/reader-large', chosenConnectionId: connection, botModel: planner.model, botModelName: planner.name,
            botModelConnectionId: connection, unavailable: [],
            models: [{ name: 'Sample reader large', model: 'sample/reader-large', connectionId: connection, webSearch: false }],
        }]
        if (endpoint === `/threads/${chat}` && method === 'DELETE') return [null, 204]
        if (endpoint === `/threads/${chat}`) return [{ ...made, botId: space.id }]
        if (endpoint === `/threads/${chat}/messages/page`) return [{ hasEarlier: false, messages: [] }]
        if (endpoint === `/threads/${chat}/messages`) return [{ runId: chat, message: {
            id: chat, threadId: chat, role: 'user', position: 1, createdAt: made.lastActivityAt, parts: [{ kind: 'text', text: body.text }],
        } }, 202]
    })
    const { origin, space, writes, errors, button, text, field, act, key, capture, last } = host
    try {
        // With nothing chosen and no default, the setting says what your chats use.
        await page.goto(origin + '/settings')
        await button('Model for your chats').scrollIntoViewIfNeeded()
        await key('Model for your chats')
        await page.waitForURL(origin + '/settings/your-chats-model')
        const follow = /^Model, Same as Bot defaults, No default is set, so Sample planner stays/
        await button(follow).waitFor()
        await capture('your-chats-setting')
        await key(follow)
        await field('Search models').waitFor()
        await text('Sign in to Sample plan before using its models.').waitFor()
        await capture('your-chats-choosing')
        await act(/^Sample house, Sample connection/)
        await button(/^Model, Sample house/).waitFor()
        assert.deepEqual(last(), { method: 'PUT', endpoint: '/chats/model',
            body: { modelConnectionId: connection, model: 'sample/house' } })
        await capture('your-chats-chosen')
        await act(/^Model, Sample house/)
        await act(/^Same as Bot defaults/)
        await button(/^Model, Same as Bot defaults/).waitFor()
        assert.deepEqual(last().body, { modelConnectionId: null, model: null })

        // A new chat says which model it starts with. Looking at the list makes nothing on the server.
        await page.goto(origin + '/chats/new')
        writes.length = 0
        const composer = page.getByRole('textbox', { name: 'Message' })
        await composer.fill('Which trail is open?')
        await key('Choose model, Sample house')
        await button(/^Default model, Sample house/).waitFor()
        await capture('new-chat-models')
        await act(/^Sample reader large, Sample connection/)
        await button('Choose model, Sample reader large').waitFor()
        assert.equal(await composer.inputValue(), 'Which trail is open?')
        assert.deepEqual(writes, [])
        await capture('new-chat-model')

        // The chat gets its model before its first message, and a refused model sends nothing.
        await act('Send')
        await page.getByRole('alert').getByText('That model is not offered by that connection.').waitFor()
        assert.deepEqual(writes.map(({ method, endpoint }) => method + ' ' + endpoint),
            ['POST /chats', `PUT /threads/${chat}/model`, `DELETE /threads/${chat}`])
        assert.equal(await composer.inputValue(), 'Which trail is open?')
        writes.length = 0
        await act('Send')
        await page.waitForURL(`${origin}/chats/${chat}`)
        assert.deepEqual(writes.slice(0, 3).map(({ method, endpoint }) => method + ' ' + endpoint),
            ['POST /chats', `PUT /threads/${chat}/model`, `POST /threads/${chat}/messages`])
        assert.deepEqual([writes[1].body.model, writes[1].body.connectionId], ['sample/reader-large', connection])
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
    }
}

async function onModels(page, size) {
    const held = Promise.withResolvers()
    const host = await memoryHost(page, size, async ({ endpoint }) => {
        if (endpoint === '/models') return [{ models: [], unavailable: [] }]
        if (!endpoint.startsWith('/model-connections/') || !endpoint.endsWith('/models')) return
        await held.promise
        return [sample]
    })
    const { origin, errors, button, text, field, act, capture } = host
    try {
        await page.goto(origin + '/connections')
        await act(/^Sample connection/)
        await text('Asking the provider which models it has.').waitFor()
        await capture('models-loading')
        held.resolve()
        await button(large).waitFor()
        await capture('models')
        await field('Search models').fill('8,192')
        await page.waitForFunction(() => document.querySelectorAll('[data-testid=ModelPickerRow]').length === 1)
        await button(/^Sample small, Price not known, Holds 8,192 tokens, Cannot call tools/).waitFor()
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
    }
}

/** Opening and searching a very long list. The time is printed, and only the counts pass or fail. */
async function twoThousand(page, size) {
    const models = Array.from({ length: 2000 }, (_, at) => model(`sample/model-${at}`, 'Sample model ' + at, {
        price: { inputPerMillion: at / 100, outputPerMillion: at / 50 }, contextSize: 8000 + at * 100, vision: at % 3 === 0,
        reasoning: at % 2 === 0,
    }))
    const host = await memoryHost(page, size, ({ endpoint }) => {
        if (endpoint === '/models') return [{ models: [], unavailable: [] }]
        if (endpoint.startsWith('/model-connections/') && endpoint.endsWith('/models')) return [models]
    })
    const { origin, bot, errors, button } = host
    // From the key or the press until the frame that shows the answer.
    const timed = (run, done) => page.evaluate(([run, done]) => new Promise(resolve => {
        const from = performance.now()
        const look = new Function('return ' + done)
        const frame = () => look() ? requestAnimationFrame(() => resolve(Math.round(performance.now() - from))) : requestAnimationFrame(frame)
        new Function(run)()
        frame()
    }), [run, done])
    try {
        await page.goto(`${origin}/crew/${bot.id}`)
        await button(/^Model,/).first().click()
        await closed(page).waitFor()
        await page.waitForLoadState('networkidle')
        const rows = 'document.querySelectorAll("[data-testid=ModelPickerRow]").length'
        const opened = await timed('document.querySelector("[data-testid=ModelPickerButton] [role=button]").click()', rows + ' > 8')
        const type = words => `const node = document.querySelector('[aria-label="Search models"]')
            Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(node, ${JSON.stringify(words)})
            node.dispatchEvent(new Event('input', { bubbles: true }))`
        const searched = await timed(type('model 1999'), rows + ' === 1')
        const cleared = await timed(type(''), rows + ' > 8')
        assert.ok(await rowsOf(page).count() < 200, 'only the rows near the screen are drawn')
        console.log(`2,000 models at ${size.width} px, ${size.theme}: opened in ${opened} ms, searched in ${searched} ms, cleared in ${cleared} ms.`)
        assert.deepEqual(errors, [])
    } catch (error) {
        await host.failed(error)
    }
}
