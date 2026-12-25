import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import test from 'node:test'
import { readComputerScreen } from '../src/computerScreenHandlers.ts'
import { picturedTool, screenStep } from '../src/screenSteps.ts'
import { projectHistory } from '../src/view.ts'

const step = (tool, args = {}) => screenStep(tool, JSON.stringify(args))

test('A step on a screen is said in words', () => {
    assert.equal(step('local.click', { element: 'e4' }), 'Click')
    assert.equal(step('local_click', { button: 'right' }), 'Right-click')
    assert.equal(step('local.click', { double: true }), 'Double-click')
    assert.equal(step('local.click', { x: 1, y: 2, toX: 30, toY: 40 }), 'Drag')
    assert.equal(step('local.click', { menu: ['File', 'Export'] }), 'Choose from a menu')
    assert.equal(step('local.key', { keys: ['ctrl', 's'] }), 'Press Ctrl+S')
    assert.equal(step('local.key', { keys: ['page_down'] }), 'Press Page Down')
    assert.equal(step('local.scroll', { direction: 'down' }), 'Scroll down')
    assert.equal(step('local.look'), 'Look at the screen')
    assert.equal(step('local.show', { marks: [{}] }), 'Point at something on the screen')
    assert.equal(step('local.show', { marks: [{}, {}] }), 'Point at 2 things on the screen')
    assert.equal(step('local.show', { marks: [] }), 'Clear the marks on the screen')
    assert.equal(step('local.browser', { action: 'doubleClick' }), 'Double-click')
    assert.equal(step('local.browser', { action: 'tabs' }), 'Use the browser')
    assert.equal(step('local.bash'), undefined)
    assert.equal(step('mail.send'), undefined)
})

test('Typed text and a letter pressed on its own are never repeated', () => {
    assert.equal(step('local.type', { text: 'hunter2' }), 'Type')
    assert.equal(step('local.browser', { action: 'type', text: 'hunter2' }), 'Type')
    for (const keys of [['h'], ['shift', 'h'], ['shift_left', '4'], ['hunter2'], ['ctrl', 'hunter2'], ['ctrl', 7], [''], [], 'enter',
        ['ctrl', 'a', 'b', 'c', 'd', 'e']]) {
        assert.equal(step('local.key', { keys }), 'Press a key', String(keys))
    }
    assert.equal(step('local.key', { keys: ['ctrl_left', 'shift', 'T'] }), 'Press Ctrl+Shift+T')
    assert.equal(step('local.key', { keys: ['f12'] }), 'Press F12')
    assert.equal(step('local.scroll', { direction: 'hunter2' }), 'Scroll')
})

test('Arguments that cannot be read still give a step', () => {
    for (const given of [undefined, '{"keys":', '[]', 'null']) {
        assert.equal(screenStep('local.key', given), 'Press a key')
        assert.equal(screenStep('local.show', given), 'Clear the marks on the screen')
    }
})

test('History says the step and keeps the name of every other tool', () => {
    const thread = { id: randomUUID(), botId: randomUUID(), isMain: true }
    const parts = [['local.click', '{}'], ['local.bash', '{}']]
        .map(([toolName, args]) => ({ kind: 'tool_call', toolCallId: randomUUID(), toolName, arguments: args }))
    const message = { id: randomUUID(), threadId: thread.id, role: 'assistant', position: 1, createdAt: '2026-12-03T10:00:00Z', parts }
    assert.deepEqual(projectHistory(thread, { messages: [message] }, randomUUID()).messages[0].tools, ['Click', 'local.bash'])
})

test('The picture is that of the newest step that ended, or of a plan still being worked through', () => {
    const tool = (toolName, state) => ({ toolName, state, toolCallId: randomUUID() })
    const clicked = tool('local.click', 'completed')
    assert.equal(picturedTool([clicked, tool('local.type', 'running'), tool('mail.send', 'completed')]), clicked)
    assert.equal(picturedTool([clicked, tool('local.type', 'denied'), tool('local.key', 'awaiting_approval')]), clicked)
    const plan = tool('local.pilot', 'running')
    assert.equal(picturedTool([clicked, plan]), plan)
    assert.equal(picturedTool([{ ...clicked, toolCallId: 'click' }]), undefined)
    assert.equal(picturedTool([]), undefined)
})

const scope = { origin: 'https://drover.example', userId: randomUUID(), email: 'sample@drover.example', spaceId: randomUUID(), generation: 1 }

function gateway(status, bytes, now = () => scope) {
    const asked = []
    return {
        asked,
        scope: now,
        authorize: async () => ({ bearer: 'sample', credentials: 'omit' }),
        onReset: () => () => {},
        fetch: async (url, init) => {
            asked.push([init.method, String(url)])
            return { ok: status < 300, status, type: 'basic', headers: new Headers(), text: async () => '', bytes: async () => bytes }
        },
    }
}

const png = new Uint8Array(24)
png.set([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 13, 0x49, 0x48, 0x44, 0x52, 0, 0, 0, 40, 0, 0, 0, 30])

test('The picture of a step is read from its own space and has its size', async () => {
    const call = randomUUID()
    const host = gateway(200, png)
    const picture = await readComputerScreen(host, { call })
    assert.deepEqual([picture.width, picture.height], [40, 30])
    assert.match(picture.uri, /^data:image\/png;base64,/)
    assert.deepEqual(host.asked, [['GET', `${scope.origin}/api/spaces/${scope.spaceId}/connectors/screens/${call}?shown=true`]])
})

test('A step without a picture is not a failure, and other answers are', async () => {
    const call = randomUUID()
    assert.equal(await readComputerScreen(gateway(404), { call }), null)
    assert.equal(await readComputerScreen(gateway(200, new Uint8Array(40)), { call }), null)
    await assert.rejects(readComputerScreen(gateway(403), { call }), { status: 403 })
    await assert.rejects(readComputerScreen(gateway(200, png), { call: '../files' }), /Choose a step/)
    await assert.rejects(readComputerScreen(gateway(200, png), { call, space: randomUUID() }), /another space/)
})

test('A picture that arrives after the space changed is dropped', async () => {
    let turn = 0
    const now = () => ++turn > 3 ? { ...scope, spaceId: randomUUID() } : scope
    await assert.rejects(readComputerScreen(gateway(200, png, now), { call: randomUUID() }))
})
