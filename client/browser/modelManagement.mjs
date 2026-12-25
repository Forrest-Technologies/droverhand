// Run in the signed-in sample context of the browser rendering proof.
import { reloadScreen, openMore } from './playwright.mjs'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'

export async function checkModelManagement(context, origin, checkLayouts) {
    const page = await context.newPage()
    page.setDefaultTimeout(5000)
    const errors = []
    page.on('pageerror', error => errors.push(error))
    const button = name => page.getByRole('button', { name, exact: true })
    const field = name => page.getByLabel(name, { exact: true })
    const text = name => page.getByText(name, { exact: true })
    const check = async name => {
        await text(name).waitFor()
        await checkLayouts(page, text(name))
    }
    const connection = {
        id: randomUUID(), kind: 'openai_compatible', name: 'Sample local endpoint',
        status: 'ready', hasKey: true,
    }
    const model = 'sample/' + 'long-model-path-'.repeat(9)
    const displayName = 'Sample planner'
    const base = {
        model, displayName, state: 'available', lastSeenAt: '2026-12-19T12:00:00Z',
        capabilities: {
            contextSize: 128000, maxOutputSize: null, streaming: true, toolCalling: true,
            vision: false, reasoning: true, reasoningEfforts: ['low', 'high'], structuredOutput: false,
            webSearch: false, speechToText: false, textToSpeech: true, realtimeVoice: false,
        },
        price: { inputPerMillion: 2, outputPerMillion: 10, cachedInputPerMillion: null, currency: 'USD' },
        traits: [], privacyMode: 'private', operatorSet: [],
    }
    const long = { ...base, model: 'sample/archive', displayName: 'Sample archive '.repeat(11).trim() }
    let entry = structuredClone(base)
    let favorite = false
    let fail = true
    let failFavorites = true
    let empty = false
    let deletes = 0
    const writes = []
    const loading = Promise.withResolvers()
    const saving = Promise.withResolvers()
    await page.route('**/model-connections', route => route.fulfill({ json: [connection] }))
    await page.route('**/spaces/*/models', async route => {
        await loading.promise
        if (failFavorites) {
            failFavorites = false
            return route.fulfill({ status: 503, json: {} })
        }
        const models = [long, entry].map(item => ({
            connectionId: connection.id, name: item.displayName, model: item.model,
            favorite: favorite && item.model === model, provider: connection.name, kindName: 'Sample',
        }))
        await route.fulfill({ json: { models, unavailable: [] } })
    })
    await page.route('**/model-favorites', async route => {
        const body = route.request().postDataJSON()
        assert.deepEqual(body, { connectionId: connection.id, model, favorite: !favorite })
        if (fail) {
            fail = false
            return route.fulfill({ status: 503, json: {} })
        }
        favorite = body.favorite
        return route.fulfill({ status: 204 })
    })
    await page.route('**/model-connections/' + connection.id + '/**', async route => {
        const request = route.request()
        const url = new URL(request.url())
        if (request.method() === 'GET') return route.fulfill({ json: empty ? [] : [long, entry] })
        if (request.method() === 'DELETE') {
            assert.equal(url.searchParams.get('model'), model)
            deletes++
            const { speechToText, textToSpeech, realtimeVoice, voiceSetByOperator } = entry.capabilities
            entry = structuredClone(base)
            Object.assign(entry.capabilities, { speechToText, textToSpeech, realtimeVoice, voiceSetByOperator })
            return route.fulfill({ status: 204 })
        }
        assert.equal(request.method(), 'PUT')
        const body = request.postDataJSON()
        assert.equal(body.model, model)
        writes.push(body)
        await saving.promise
        if (url.pathname.endsWith('/vision')) {
            entry.capabilities.vision = body.readsImages
            entry.capabilities.visionSetByOperator = body.readsImages
            entry.operatorSet.push('vision')
        } else if (url.pathname.endsWith('/voice')) {
            const { model, ...flags } = body
            Object.assign(entry.capabilities, flags, { voiceSetByOperator: true })
        } else {
            Object.assign(entry.capabilities, body.capabilities)
            Object.assign(entry.price, body.pricing)
            entry.operatorSet = Object.keys({ ...body.capabilities, ...body.pricing }).filter(k => k !== 'currency')
        }
        return route.fulfill({ json: entry })
    })
    await page.goto(origin)
    // A row's name goes on with the facts and the ID of its model.
    const row = button(new RegExp('^' + displayName + ', '))
    await openMore(page)
    await button('Connections').click()
    await button(connection.name).press('Enter')
    await check('Loading favorites…')
    loading.resolve()
    await check('Couldn’t load favorites.')
    await row.waitFor()
    await button('Try again').press('Enter')
    const star = button('Add Sample planner to favorites')
    const unstar = button('Remove Sample planner from favorites')
    await star.waitFor()
    await check('Saved models')
    const search = field('Search models')
    await search.fill('nothing-matches')
    await check('No model matches “nothing-matches”.')
    await search.fill('long-model-path')
    const refreshing = Promise.withResolvers()
    await page.route('**/model-connections/' + connection.id + '/models', async route => {
        await refreshing.promise
        await route.fallback()
    }, { times: 1 })
    await button('Reload saved connections').click()
    await text('Refreshing saved models…').waitFor()
    assert.equal(await search.inputValue(), 'long-model-path')
    assert.equal(await row.isDisabled(), true)
    refreshing.resolve()
    await star.waitFor()
    await star.press('Space')
    await page.getByRole('alert').getByText(/Couldn’t save this favorite/).waitFor()
    await checkLayouts(page, search)
    await star.click()
    await unstar.waitFor()
    await search.fill('')
    await field('Favorites only').press('Space')
    assert.equal(await button(new RegExp('^' + long.displayName)).count(), 0)
    await page.route('**/model-connections/' + connection.id + '/models',
        route => route.fulfill({ status: 503, json: {} }), { times: 1 })
    await row.press('Enter')
    await button('Try again').click()
    await check('Model details')
    await button('Edit capabilities').waitFor()
    await button('Edit capabilities').click()
    await checkLayouts(page, field('Context length'))
    await field('Context length').fill('0')
    await button('Save changes').press('Enter')
    await page.getByRole('alert').getByText(/1 token/).waitFor()
    assert.equal(writes.length, 0)
    await field('Context length').fill('32000')
    await button('Tool calls, No').click()
    await button('Save changes').click()
    await button('Saving…').waitFor()
    saving.resolve()
    await check('Changes saved.')
    assert.deepEqual(writes[0], { model, capabilities: { contextSize: 32000, toolCalling: false }, pricing: null })
    await button('Edit pricing').press('Enter')
    await checkLayouts(page, field('Input price'))
    await field('Input price').fill('0')
    await field('Output price').fill('0.123456')
    await button('Save changes').click()
    await text('Changes saved.').waitFor()
    assert.deepEqual(writes[1].pricing, { inputPerMillion: 0, outputPerMillion: 0.123456 })
    assert.deepEqual(writes[1].capabilities, writes[0].capabilities)
    await button('Edit capabilities').click()
    await button('Image input, Yes').press('Space')
    await button('Save changes').click()
    await text('Changes saved.').waitFor()
    assert.deepEqual(writes[2], { model, readsImages: true })
    await button('Edit voice').click()
    await field('Transcription').press('Space')
    await check('Edit voice')
    await button('Save changes').press('Space')
    await text('Set by an administrator').waitFor()
    assert.deepEqual(writes[3], { model, speechToText: true, textToSpeech: true, realtimeVoice: false })
    await button('Edit pricing').click()
    await field('Input price').fill('4')
    entry.price.inputPerMillion = 3
    await button('Save changes').click()
    await page.getByRole('alert').getByText(/Someone else changed/).waitFor()
    assert.equal(await field('Input price').inputValue(), '4')
    assert.equal(writes.length, 4)
    await button('Discard and reload').press('Enter')
    await button('Reset overrides').click()
    await check('Reset overrides?')
    await button('Cancel').click()
    assert.equal(deletes, 0)
    await button('Reset overrides').press('Enter')
    entry.price.inputPerMillion = 5
    await button('Confirm reset').press('Space')
    await page.getByRole('alert').getByText(/Someone else changed/).waitFor()
    assert.equal(deletes, 0)
    await button('Discard and reload').click()
    await button('Reset overrides').click()
    await button('Confirm reset').click()
    await text('Overrides reset.').waitFor()
    await button('Edit pricing').waitFor()
    await text('Set by an administrator').waitFor()
    assert.equal(deletes, 1)
    assert.equal(await button('Reset overrides').count(), 0)
    await button('Back to catalog').press('Enter')
    empty = true
    await button('Reload saved connections').click()
    await check('No models are saved in this catalog.')
    empty = false

    await page.route('**/api/session', async route => {
        const session = await (await route.fetch()).json()
        session.spaces[0].role = 'member'
        await route.fulfill({ json: session })
    })
    await reloadScreen(page, origin, '/connections')
    await openMore(page, true)
    await button('Connections').press('Enter')
    await button(connection.name).click()
    await unstar.waitFor()
    await row.click()
    await check('Pricing')
    for (const title of ['Edit pricing', 'Edit voice', 'Edit capabilities', 'Reset overrides']) {
        assert.equal(await button(title).count(), 0)
    }
    await unstar.press('Space')
    await star.waitFor()
    assert.equal(favorite, false)
    await page.unroute('**/api/session')
    for (const path of ['bots', 'threads']) {
        await page.route('**/spaces/*/' + path, route => route.fulfill({ json: [] }))
    }
    await reloadScreen(page, origin, '/connections')
    await button('Chats').click()
    await button('Set up your first bot').click()
    await button(connection.name).click()
    await button('Use this connection').click()
    await button('Model, none chosen').press('Enter')
    await star.press('Enter')
    await unstar.waitFor()
    await check('Enter a model ID')
    await field('Favorites only').click()
    await row.click()
    await button(new RegExp('^Model, ' + displayName + ', ')).waitFor()
    assert.deepEqual(errors, [])
    await page.close()
}
