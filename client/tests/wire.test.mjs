import test from 'node:test'
import assert from 'node:assert/strict'
import { cookieJar } from '../src/cookies.ts'
import { parseOrigin } from '../src/origin.ts'
import { readEnvelope, takeFrames } from '../src/sse.ts'
import { applyRunEvent, liveRun } from '../src/view.ts'

test('an origin is the https server, or loopback http, and nothing else', () => {
    assert.equal(parseOrigin('example.com'), 'https://example.com')
    assert.equal(parseOrigin('https://example.com/'), 'https://example.com')
    assert.equal(parseOrigin('http://127.0.0.1:8080'), 'http://127.0.0.1:8080')
    assert.equal(parseOrigin('http://localhost'), 'http://localhost')
    assert.equal(parseOrigin('http://[::1]:8080'), 'http://[::1]:8080')
    assert.throws(() => parseOrigin('http://example.com'), /HTTPS origin/)
    assert.throws(() => parseOrigin('https://user:secret@example.com'), /username or password/)
    assert.throws(() => parseOrigin('https://example.com/api'), /only the origin/)
    assert.throws(() => parseOrigin(''), /address/)
})

test('cookies set by one origin are not sent to another', () => {
    const jar = cookieJar()
    jar.store('http://127.0.0.1:1', 'XSRF-TOKEN=alpha; Path=/; Secure')
    jar.store('http://127.0.0.1:1', 'Session=alpha-session; Path=/; Expires=Wed, 21 Oct 2099 00:00:00 GMT')
    jar.store('http://127.0.0.1:1', 'Gone=; Path=/; Max-Age=0')
    assert.equal(jar.header('http://127.0.0.1:2'), null)
    assert.equal(jar.get('http://127.0.0.1:1', 'XSRF-TOKEN'), 'alpha')
    assert.equal(jar.get('http://127.0.0.1:1', 'Gone'), null)
    assert.match(jar.header('http://127.0.0.1:1'), /Session=alpha-session/)
    jar.clear('http://127.0.0.1:1')
    assert.equal(jar.header('http://127.0.0.1:1'), null)
})

test('sse frames survive a split chunk and ignore heartbeats', () => {
    const first = takeFrames('id: 1\ndata: {"seq":1,"runId":"run","type":"run.started","data":"{}"}')
    assert.deepEqual(first.frames, [])
    const second = takeFrames(first.rest + '\n\n: keep-alive\n\n')
    assert.equal(second.frames.length, 1)
    assert.equal(second.frames[0].id, '1')
    assert.equal(readEnvelope(second.frames[0]).seq, 1)
    const cr = takeFrames('data: {"seq":2,"runId":"run","type":"run.started","data":"{}"}')
    const done = takeFrames(cr.rest + '\r\n\r\n')
    assert.equal(done.frames.length, 1)
    assert.equal(readEnvelope(done.frames[0]).type, 'run.started')
})

test('a replayed run event does not change the activity twice', () => {
    const live = liveRun()
    const root = 'run-1'
    const delta = (seq, text) => ({
        seq,
        runId: root,
        type: 'message.delta',
        data: JSON.stringify({ messageId: 'm', partIndex: 0, kind: 'text', text }),
    })
    assert.equal(applyRunEvent(live, delta(1, 'Hel'), root), 'view')
    assert.equal(applyRunEvent(live, delta(1, 'Hel'), root), 'duplicate')
    assert.equal(applyRunEvent(live, { ...delta(2, 'lo'), runId: 'child', type: 'run.completed' }, root), 'cursor')
    assert.equal(live.text, 'Hel')
    assert.equal(live.status, 'queued')
    const createdAt = '2026-12-18T15:04:00.000Z'
    const data = JSON.stringify({ toolCallId: 'sample' })
    applyRunEvent(live, { seq: 3, runId: root, type: 'tool.requested', data }, root)
    applyRunEvent(live, { seq: 4, runId: root, type: 'tool.approval_requested', data, createdAt }, root)
    assert.equal(live.tools.get('sample').approvalRequestedAt, createdAt)
})
