import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import {
    createScrollController,
    isTouchKeyboardPlatform,
    measureViewport,
    replyTopOffset,
    sameViewportMetrics,
    shouldDismissOnSend,
} from '../src/chatScroll.ts'

function harness(initialFollowing = true) {
    let now = 0
    let frames = []
    let timers = []
    const events = []
    let interrupted = 0
    let settleRequests = 0

    const controller = createScrollController(
        {
            frame(run) {
                const entry = { run, cancelled: false }
                frames.push(entry)
                return () => {
                    entry.cancelled = true
                }
            },
            after(ms, run) {
                const entry = { at: now + ms, run, cancelled: false }
                timers.push(entry)
                return () => {
                    entry.cancelled = true
                }
            },
            scrollToEnd() {
                events.push(['end'])
            },
            scrollToOffset(offset) {
                events.push(['offset', offset])
            },
            onInterrupt() {
                interrupted++
            },
            onSettleNeeded() {
                settleRequests++
            },
        },
        initialFollowing,
    )

    function runFrames() {
        const batch = frames
        frames = []
        for (const item of batch) if (!item.cancelled) item.run()
    }

    function advance(ms) {
        now += ms
        while (true) {
            timers.sort((a, b) => a.at - b.at)
            const next = timers.find((t) => !t.cancelled && t.at <= now)
            if (!next) break
            next.cancelled = true
            next.run()
        }
        timers = timers.filter((t) => !t.cancelled)
    }

    return {
        controller,
        events,
        runFrames,
        advance,
        interrupted: () => interrupted,
        settleRequests: () => settleRequests,
    }
}

test('viewport metrics stay equal across keyboard animation pixel steps', () => {
    const a = measureViewport(390, 720, false, 1, 390)
    const b = measureViewport(390, 680, false, 1, 390)
    const c = measureViewport(390, 410, false, 1, 390)
    assert.equal(sameViewportMetrics(a, b), true)
    assert.equal(sameViewportMetrics(a, c), false)
    assert.equal(c.short, true)
    assert.equal(a.narrow, true)
    assert.equal(measureViewport(800, 720, false, 1, 800).narrow, false)
})

test('soft keyboard dismissal targets touch mobile without interrupting desktop or hardware Return', () => {
    assert.equal(isTouchKeyboardPlatform('ios', false), true)
    assert.equal(isTouchKeyboardPlatform('android', false), true)
    assert.equal(isTouchKeyboardPlatform('ios', true), false)
    assert.equal(isTouchKeyboardPlatform('web', false), false)
    assert.equal(isTouchKeyboardPlatform('windows', false), false)

    assert.equal(shouldDismissOnSend('ios', false, false), true)
    assert.equal(shouldDismissOnSend('ios', false, true), false)
    assert.equal(shouldDismissOnSend('android', false, false), true)
    assert.equal(shouldDismissOnSend('ios', true, false), false)
    assert.equal(shouldDismissOnSend('web', false, false), false)
})

test('replyTopOffset stays exact even when cards and notices sit below the streaming reply', () => {
    // Footer contains header (40) + liveReply (300) + card (260) = 600; reply sits at y=40 inside footer.
    assert.equal(replyTopOffset(4615, 600, 40, 300, 15), 4040)
    // When nothing sits below liveReply (footerHeight = 340, y = 40), equals body - replyHeight - padding.
    assert.equal(replyTopOffset(4355, 340, 40, 300, 15), 4040)
    // Fallback before footer measurement matches legacy calculation.
    assert.equal(replyTopOffset(4315, 0, 0, 300, 15), 4000)
})

test('touchStart cancels queued scrollToEnd and landing immediately so user gestures always win', () => {
    const { controller, events, runFrames, interrupted } = harness(true)
    controller.setBodyHeight(3000)
    controller.onViewportLayout(390, 700, { ready: true, older: false, positions: new Map() })
    controller.settle({
        older: false,
        run: 'run-1',
        footerHeight: 200,
        reading: 'FollowLatest',
        approval: false,
        paddingBottom: 15,
        onPastStart() {},
        onAway() {},
    })
    controller.touchStart()
    assert.equal(interrupted(), 1)
    runFrames()
    assert.deepEqual(events, [])
    controller.touchEnd()
    assert.equal(controller.userActive, false)
})

test('iOS non-zero lift velocity without momentumBegin clears dragging via watchdog', () => {
    const { controller, advance } = harness(true)
    controller.onViewportLayout(390, 700, { ready: true, older: false, positions: new Map() })
    controller.beginDrag()
    assert.equal(controller.dragging, true)
    controller.endDrag(0.35)
    assert.equal(controller.dragging, true)
    advance(120)
    assert.equal(controller.dragging, false)
    assert.equal(controller.userActive, false)
})

test('real momentumBegin cancels watchdog and holds until momentumEnd', () => {
    const { controller, advance } = harness(true)
    controller.beginDrag()
    controller.endDrag(1.8)
    advance(40)
    controller.momentumBegin()
    advance(500)
    assert.equal(controller.dragging, true)
    controller.momentumEnd()
    assert.equal(controller.dragging, false)
})

test('vertical-only viewport resize and normal cell layouts never snap a reader back', () => {
    const { controller, events, runFrames } = harness(false)
    const positions = new Map([
        ['a', { y: 0, height: 400 }],
        ['b', { y: 410, height: 500 }],
    ])
    controller.onViewportLayout(390, 700, { ready: true, older: false, positions })
    controller.beginDrag()
    controller.onScroll({
        contentHeight: 2000,
        viewHeight: 700,
        viewWidth: 390,
        contentOffsetY: 510,
        older: false,
        positions,
    })
    controller.endDrag(0)
    assert.equal(controller.following, false)
    assert.deepEqual(controller.anchor, { id: 'b', progress: 0.2 })

    // Keyboard opens/closes (height changes, width stays 390): must not call scrollToOffset.
    controller.onViewportLayout(390, 400, { ready: true, older: false, positions })
    // Arbitrary cell layout jitter while reading: must not call scrollToOffset.
    controller.onCellLayout('b', { y: 460, height: 520 })
    runFrames()
    assert.deepEqual(events, [])
})

test('width resize arms a one-shot anchor restore and disarms after reflow or touch', () => {
    const { controller, events, runFrames, advance } = harness(false)
    const positions = new Map([
        ['a', { y: 0, height: 400 }],
        ['b', { y: 400, height: 400 }],
    ])
    controller.onViewportLayout(390, 700, { ready: true, older: false, positions })
    controller.beginDrag()
    controller.onScroll({
        contentHeight: 2000,
        viewHeight: 700,
        viewWidth: 390,
        contentOffsetY: 600,
        older: false,
        positions,
    })
    controller.endDrag(0)
    assert.deepEqual(controller.anchor, { id: 'b', progress: 0.5 })

    // Rotate phone (width 390 -> 844): arms one-shot restore window and seeks immediately.
    controller.onViewportLayout(844, 390, { ready: true, older: false, positions })
    runFrames()
    assert.deepEqual(events, [['offset', 600]])

    // Cell re-wraps inside the 250ms reflow window: anchor restores to new y + height * 0.5.
    controller.onCellLayout('b', { y: 200, height: 240 })
    runFrames()
    assert.deepEqual(events, [
        ['offset', 600],
        ['offset', 320],
    ])

    // Once the reflow window expires, later layout changes do not hijack scroll.
    advance(260)
    controller.onCellLayout('b', { y: 260, height: 240 })
    runFrames()
    assert.equal(events.length, 2)
})

test('PauseAtStart pauses at the live reply top even when cards render below it in the footer', () => {
    const { controller, events, runFrames } = harness(true)
    const awayStates = []
    controller.onViewportLayout(390, 600, { ready: true, older: false, positions: new Map() })
    controller.setBodyHeight(2215)
    controller.latest()
    runFrames()
    events.length = 0

    // Footer = 900px total (header 40 + liveReply 500 + card 360), reply starts at y=40 inside footer.
    // replyTop = 2215 - 900 - 15 + 40 = 1340; scrollableHeight = 2215 - 600 = 1615 >= 1340.
    controller.settle({
        older: false,
        run: 'run-2',
        reply: { id: 'run-2', y: 40, height: 500 },
        footerHeight: 900,
        reading: 'PauseAtStart',
        approval: false,
        paddingBottom: 15,
        onPastStart() {},
        onAway: (value) => awayStates.push(value),
    })
    runFrames()
    runFrames()
    assert.deepEqual(awayStates, [true])
    assert.equal(controller.following, false)
    assert.deepEqual(events, [['offset', 1340]])
})

test('hidden 0x0 viewport layouts (e.g. FilePreview or expanded call) do not reset width or seek', () => {
    const { controller, events, runFrames } = harness(false)
    const positions = new Map([['a', { y: 400, height: 100 }]])
    controller.onViewportLayout(420, 700, { ready: true, older: false, positions })
    controller.beginDrag()
    controller.onScroll({
        contentHeight: 2000,
        viewHeight: 700,
        viewWidth: 420,
        contentOffsetY: 450,
        older: false,
        positions,
    })
    controller.endDrag(0)
    events.length = 0

    // Hiding the chat container under display:'none' may report 0x0; reopening restores 420x700.
    controller.onViewportLayout(0, 0, { ready: true, older: false, positions })
    controller.onViewportLayout(420, 700, { ready: true, older: false, positions })
    runFrames()
    assert.equal(controller.listWidth, 420)
    assert.equal(controller.listHeight, 700)
    assert.deepEqual(events, [])
})

test('ChatComposer does not combine React.memo with useEffectEvent (stale on Windows React 19.2)', () => {
    const source = readFileSync(new URL('../src/ChatComposer.tsx', import.meta.url), 'utf8')
    assert.equal(/\buseEffectEvent\s*\(/.test(source), false)
})
