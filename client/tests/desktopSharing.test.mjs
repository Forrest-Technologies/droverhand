import test from 'node:test'
import assert from 'node:assert/strict'
import { DesktopSharing, desktopActivity, desktopPlace } from '../src/desktopSharing.ts'

const screen = { control: false, paused: false, inUse: false, bot: null, app: null, escStops: true, problem: null, asking: null }
const asking = { id: 'q1', bot: 'Rowan', app: 'Notepad', canRemember: true }
const state = (phase, more = {}) => ({ phase, notice: '', person: null, folders: [], screen: null, ...more })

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

test('a pairing with another server names that server', () => {
    const person = { computer: '1', name: 'PC', account: 'Sam', space: 'Home', origin: 'https://drover.example' }
    assert.equal(desktopPlace(person, 'https://Drover.example/'), 'Sam in Home')
    assert.equal(desktopPlace(person, 'https://other.example'), 'Sam in Home on https://drover.example')
})
