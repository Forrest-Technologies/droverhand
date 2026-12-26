import test from 'node:test'
import assert from 'node:assert/strict'
import { DesktopSharing, canSetUp, canShareScreen, desktopActivity, desktopPlace, needsSetup, setupBlock, setupStep } from '../src/desktopSharing.ts'

const screen = { control: false, paused: false, inUse: false, bot: null, app: null, escStops: true, problem: null, asking: null }
const asking = { id: 'q1', bot: 'Rowan', app: 'Notepad', canRemember: true }
const state = (phase, more = {}) => ({ phase, notice: '', person: null, folders: [], screen: null, setup: null, ...more })

function host({ fail } = {}) {
    const sent = []
    const notices = []
    let receive
    const desktop = new DesktopSharing({
        open: async () => {
            if (fail) throw new Error(fail)
            sent.push('open')
        },
        send: async (command) => void sent.push(JSON.parse(command)),
        pickFolder: async () => null,
        listen: (handler) => void (receive = handler),
        notify: (...words) => void notices.push(words),
    })
    return { desktop, sent, notices, report: (value) => receive(value && JSON.stringify(value)), raw: (line) => receive(line) }
}

test('the helper starts once and commands wait for it', async () => {
    const { desktop, sent, report } = host()
    await desktop.stop()
    assert.deepEqual(sent, [])
    await desktop.open()
    await desktop.open()
    report(state('ready'))
    await desktop.start({ folders: [], screen: false, control: true })
    await desktop.pause(true)
    assert.deepEqual(sent, ['open', { do: 'start', folders: [], screen: false, control: false }, { do: 'pause' }])
})

test('another desktop control program is named as the reason', async () => {
    const { desktop, raw } = host()
    await desktop.open()
    raw('busy')
    assert.match(desktop.get().notice, /Another desktop control program/)
    assert.equal(desktop.get().phase, 'closed')
})

test('a pairing that could not be read is read again on request', async () => {
    const { desktop, sent, report } = host()
    await desktop.open()
    report(state('unavailable'))
    await desktop.open()
    assert.deepEqual(sent, ['open', { do: 'load' }])
})

test('a helper that cannot start or ends says that nothing is shared', async () => {
    const broken = host({ fail: 'Close DroverHand and open it again.' })
    await broken.desktop.open()
    assert.equal(broken.desktop.get().phase, 'closed')
    assert.equal(broken.desktop.get().notice, 'Close DroverHand and open it again.')

    const { desktop, report, raw } = host()
    let changes = 0
    const leave = desktop.subscribe(() => changes++)
    await desktop.open()
    report(state('sharing', { screen, folders: ['C:\\Work'] }))
    raw('not json')
    raw('{"phase":1}')
    assert.equal(desktop.get().phase, 'sharing')
    report('')
    assert.deepEqual(desktop.get(), state('closed', { notice: 'Desktop control stopped, so nothing is shared.' }))
    assert.equal(changes, 3)
    leave()
    await desktop.open()
    assert.equal(changes, 3)
    assert.equal(desktop.get().phase, 'loading')
})

test('a helper that ends between sessions can be started again', async () => {
    const { desktop, report } = host()
    await desktop.open()
    report('')
    assert.match(desktop.get().notice, /Reinstall/)
    await desktop.open()
    report(state('ready'))
    report('')
    assert.equal(desktop.get().notice, 'Desktop control stopped. Try again.')
})

test('each question is announced once', async () => {
    const { desktop, notices, sent, report } = host()
    await desktop.open()
    report(state('sharing', { screen: { ...screen, asking } }))
    report(state('sharing', { screen: { ...screen, asking, inUse: true } }))
    assert.deepEqual(notices, [['Rowan is waiting for you', 'Allow it to use Notepad?']])
    await desktop.answer('q1', 'once')
    assert.deepEqual(sent.at(-1), { do: 'answer', id: 'q1', choice: 'once' })
    report(state('sharing', { screen }))
    report(state('sharing', { screen: { ...screen, asking: { ...asking, id: 'q2' } } }))
    assert.equal(notices.length, 2)
})

test('the sharing bar says what is happening', () => {
    assert.equal(desktopActivity(state('sharing')), 'Bots can use the folders you shared from this computer.')
    assert.equal(desktopActivity(state('sharing', { screen })), 'Bots can ask to use this screen. Press Esc to pause.')
    assert.equal(
        desktopActivity(state('sharing', { screen: { ...screen, inUse: true, bot: 'Rowan', app: 'Notepad', escStops: false } })),
        'Rowan is using Notepad.',
    )
    assert.equal(desktopActivity(state('sharing', { screen: { ...screen, paused: true } })), 'Screen access is paused.')
    assert.equal(desktopActivity(state('sharing', { screen: { ...screen, problem: 'Driver gone.' } })), 'Driver gone.')
})

test('the sharing bar says that the server is away and clears when it is back', () => {
    const away = 'The server cannot be reached. DroverHand keeps trying.'
    assert.equal(desktopActivity(state('sharing', { offline: true })), away)
    assert.equal(desktopActivity(state('sharing', { offline: true, screen: { ...screen, inUse: true } })), away)
    assert.match(desktopActivity(state('stopping', { offline: true })), /^Stopping/)
    assert.match(desktopActivity(state('sharing', { offline: false })), /folders you shared/)
})

test('a reason against the screen keeps it off, and an older helper gives none', async () => {
    const block = { reason: 'Your desktop uses Wayland.', fix: null }
    assert.equal(canShareScreen(state('ready', { block })), false)
    assert.equal(canShareScreen(state('ready', { block: null })), true)
    assert.equal(canShareScreen(state('ready')), true)
    assert.equal(canShareScreen(state('ready', { block: null, setup: setup(true, false) })), false)

    const { desktop, report } = host()
    await desktop.open()
    report(state('ready', { block }))
    assert.deepEqual(desktop.get().block, block)
    report(state('ready', { block: null }))
    assert.equal(desktop.get().block, null)
})

test('a pairing with another server names that server', () => {
    const person = { computer: '1', name: 'PC', account: 'Sam', space: 'Home', origin: 'https://drover.example' }
    assert.equal(desktopPlace(person, 'https://Drover.example/'), 'Sam in Home')
    assert.equal(desktopPlace(person, 'https://other.example'), 'Sam in Home on https://drover.example')
})

const person = { computer: '1', name: 'Mac', account: 'Sam', space: 'Home', origin: 'https://drover.example' }
const setup = (accessibility, recording, value = 'open') => ({ state: value, accessibility, recording })

test('the setup opens the first step that is missing and resumes there', () => {
    assert.equal(setupStep(state('unpaired', { setup: setup(true, true) })), 'pair')
    assert.equal(setupStep(state('ready', { person, setup: setup(false, true) })), 'accessibility')
    assert.equal(setupStep(state('ready', { person, setup: setup(true, false) })), 'recording')
    assert.equal(setupStep(state('ready', { person, setup: setup(true, true) })), 'share')
    assert.equal(setupStep(state('starting', { person, screen, setup: setup(true, true) })), 'share')
    assert.equal(setupStep(state('sharing', { person, screen, setup: setup(true, true) })), 'done')
    assert.equal(setupStep(state('sharing', { person, setup: setup(true, true) })), 'share')
})

test('only a Mac with a missing permission needs the setup', () => {
    assert.equal(needsSetup(state('ready')), false)
    assert.equal(needsSetup(state('ready', { setup: setup(false, false, 'checking') })), false)
    assert.equal(needsSetup(state('ready', { setup: setup(true, true) })), false)
    assert.equal(needsSetup(state('ready', { setup: setup(true, false) })), true)
    assert.equal(setupBlock(state('ready', { setup: setup(false, false) })), '')
    assert.match(setupBlock(state('ready', { setup: setup(false, false, 'tooOld') })), /14\.4/)
    assert.match(setupBlock(state('ready', { setup: setup(false, false, 'unsigned') })), /signed build/)
    for (const [value, expected] of [['open', true], ['noSession', true], ['tooOld', false], ['unsigned', false], ['checking', false]])
        assert.equal(canSetUp(state('ready', { setup: setup(false, false, value) })), expected)
})

test('the setup sends one command for a check and for each permission', async () => {
    const { desktop, sent, report } = host()
    await desktop.open()
    report(state('ready', { setup: setup(false, false) }))
    await desktop.check()
    await desktop.allow('recording')
    assert.deepEqual(sent, ['open', { do: 'check' }, { do: 'allow', permission: 'recording' }])
})
