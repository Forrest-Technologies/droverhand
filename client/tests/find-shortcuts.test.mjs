import test from 'node:test'
import assert from 'node:assert/strict'
import { createFindShortcuts, findCommand } from '../src/findShortcuts.ts'
import { aim, land, landingOffset } from '../src/findLanding.ts'

test('only the find keys are taken, and the stepping keys only while the bar is open', () => {
    const ctrl = key => ({ key, ctrlKey: true })
    const meta = key => ({ key, metaKey: true })
    for (const press of [ctrl('f'), meta('f'), ctrl('F')]) {
        assert.equal(findCommand(press, false), 'find')
        assert.equal(findCommand({ ...press, shiftKey: true }, false), 'global')
    }
    for (const press of [{ key: 'F3' }, ctrl('g'), meta('G')]) {
        assert.equal(findCommand(press, false), undefined)
        assert.equal(findCommand(press, true), 'next')
        assert.equal(findCommand({ ...press, shiftKey: true }, true), 'previous')
    }
    for (const press of [{ key: 'f' }, { key: 'g' }, { ...ctrl('f'), altKey: true }, { ...ctrl('f'), isComposing: true },
        ctrl('F3'), ctrl('h'), { key: 'Escape' }]) assert.equal(findCommand(press, true), undefined, JSON.stringify(press))
})

test('commands go to the open conversation, and to chat search anywhere else', () => {
    const calls = []
    const router = createFindShortcuts()
    let open = false
    let ready = true
    assert.equal(router.run('find'), false)
    const leaveSearch = router.search(() => calls.push('search'))
    assert.ok(router.run('find'))
    const leave = router.conversation({
        ready: () => ready, open: () => open,
        find: () => calls.push('find'), next: () => calls.push('next'), previous: () => calls.push('previous'),
    })
    assert.ok(router.run('find'))
    assert.ok(router.run('global'))
    assert.equal(router.run('next'), false)
    open = true
    assert.ok(router.open)
    assert.ok(router.run('next') && router.run('previous'))
    assert.deepEqual(calls, ['search', 'find', 'search', 'next', 'previous'])
    for (const unknown of ['', 'close', 'constructor', 'ready']) assert.equal(router.run(unknown), false)
    ready = false
    assert.equal(router.open, false)
    assert.equal(router.run('find'), false, 'a file preview leaves the key to the browser')
    leave()
    leaveSearch()
    assert.equal(router.run('global'), false)
    assert.equal(calls.length, 5)
})

function screen({ y, view = 300, body = 3000, drawn = true, reach = () => body }) {
    const frames = []
    const seen = { offset: 0, scrolls: 0, approaches: 0, landed: undefined, stopped: false, drawn }
    const stop = land({
        frame: run => frames.push(run),
        measure: done => done(seen.drawn ? { y: seen.y ?? y, offset: seen.offset, view, body } : undefined),
        approach: () => reach(++seen.approaches, seen),
        scroll: offset => {
            seen.offset = offset
            seen.scrolls++
        },
        interrupted: () => seen.stopped,
        landed: offset => { seen.landed = offset },
    })
    return { seen, stop, run: (count = Infinity) => {
        for (let left = count; left && frames.length; left--) frames.shift()()
    } }
}

test('landing puts the match in the middle third and stays put when it is there', () => {
    assert.equal(landingOffset({ y: 1000, offset: 0, view: 300, body: 3000 }), 850)
    assert.equal(landingOffset({ y: 1000, offset: 900, view: 300, body: 3000 }), undefined)
    assert.equal(landingOffset({ y: 20, offset: 0, view: 300, body: 3000 }), undefined, 'the top can come no closer')
    assert.equal(landingOffset({ y: 2990, offset: 0, view: 300, body: 3000 }), 2700)
    const { seen, run } = screen({ y: 1000 })
    run()
    assert.deepEqual([seen.scrolls, seen.landed, seen.approaches], [1, 850, 0])
})

test('landing goes on for as long as the list still draws rows on the way', () => {
    const { seen, run } = screen({ y: 90_000, body: 100_000, drawn: false, reach: (approaches, seen) => {
        seen.drawn = approaches === 200
        return approaches * 500
    } })
    run()
    assert.equal(seen.approaches, 200)
    assert.equal(seen.landed, 89_850)
})

test('landing finds a row that the list takes to be somewhere else', () => {
    assert.deepEqual([0, 1, 2, 3, 4].map(aim), [0, 4, -4, 8, -8])
    for (const wrong of [-18, 0, 18]) {
        // The list draws some screens on each side of the place it scrolls to.
        const { seen, run } = screen({ y: 40_000, body: 90_000, drawn: false, reach: (approaches, seen) => {
            seen.drawn = Math.abs(aim(approaches - 1) - wrong) <= 2
            return 90_000
        } })
        run()
        assert.ok(seen.drawn, wrong + ' screens off')
        assert.equal(seen.landed, 39_850)
    }
})

test('landing waits for a far row, follows a row that grows and gives way to the person', () => {
    const far = screen({ y: 1000, drawn: false })
    far.run(8)
    assert.equal(far.seen.approaches, 3)
    far.seen.drawn = true
    far.run(2)
    far.seen.y = 1400
    far.run()
    assert.equal(far.seen.landed, 1250)
    const gone = screen({ y: 1000, drawn: false })
    gone.run()
    assert.equal(gone.seen.landed, undefined)
    const moved = screen({ y: 1000 })
    moved.seen.stopped = true
    moved.run()
    assert.equal(moved.seen.scrolls, 0)
    const stopped = screen({ y: 1000 })
    stopped.stop()
    stopped.run()
    assert.equal(stopped.seen.scrolls, 0)
})
