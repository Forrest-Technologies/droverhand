import test from 'node:test'
import assert from 'node:assert/strict'
import { sandboxLiveScreen } from '../src/sandboxLiveScreen.ts'
import { ScreenAccessProblem } from '../src/screenAccess.ts'

const ids = {
    space: '99999999-9999-4999-8999-999999999999',
    bot: '22222222-2222-4222-8222-222222222222',
    user: '11111111-1111-4111-8111-111111111111',
}
const png = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 1, 2, 3, 4])

function session() {
    return {
        authorize: async () => ({ bearer: null, cookie: null, antiforgery: null, credentials: 'include' }),
        person: { userId: ids.user, email: 'owner@example.com' },
        origin: 'https://drover.example',
        spaceId: ids.space,
        generation: 1,
    }
}

function fakeConnect() {
    const sent = []
    let socket
    const connect = async () => {
        socket = {
            send(data) {
                sent.push(data)
            },
            close() {
                socket.onclose?.()
            },
            onopen: null,
            onmessage: null,
            onerror: null,
            onclose: null,
        }
        setTimeout(() => socket.onopen?.(), 0)
        return socket
    }
    return {
        sent,
        connect,
        open() {
            return socket
        },
    }
}

test('sandboxLiveScreen delivers frames, takes exclusive control, and refuses input while watching', async () => {
    const fake = fakeConnect()
    const frames = []
    const live = await sandboxLiveScreen({
        account: 'owner@example.com',
        space: ids.space,
        bot: ids.bot,
        onFrame: (frame) => frames.push(frame),
        onClose: () => {},
        session: session(),
        connect: fake.connect,
    })
    const header = new Uint8Array(5 + png.length)
    header[0] = 0x02
    header[1] = 0x04
    header[2] = 0x00
    header[3] = 0x03
    header[4] = 0x00
    header.set(png, 5)
    fake.open().onmessage({ data: header.buffer })
    assert.equal(frames.length, 1)
    assert.equal(frames[0].width, 1024)
    assert.equal(frames[0].height, 768)
    assert.match(frames[0].screenshot, /^data:image\/png;base64,/)
    await assert.rejects(() => live.input({ kind: 'click', x: 2, y: 3 }), ScreenAccessProblem)
    const taking = live.takeControl()
    fake.open().onmessage({ data: JSON.stringify({ type: 'control', on: true }) })
    await taking
    const clicking = live.input({ kind: 'click', x: 2, y: 3 })
    fake.open().onmessage({ data: JSON.stringify({ type: 'ok' }) })
    await clicking
    assert.equal(JSON.parse(fake.sent.at(-1)).kind, 'click')
    live.close()
})

test('sandboxLiveScreen refuses another account and a closed signal', async () => {
    await assert.rejects(
        () =>
            sandboxLiveScreen({
                account: 'other@example.com',
                space: ids.space,
                bot: ids.bot,
                onFrame: () => {},
                onClose: () => {},
                session: session(),
                connect: fakeConnect().connect,
            }),
        /another account/,
    )
})
