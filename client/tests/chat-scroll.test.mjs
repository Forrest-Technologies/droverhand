import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import {
    createScrollController,
    earlierScrollThreshold,
    isNearStart,
    isTouchKeyboardPlatform,
    measureViewport,
    replyTopOffset,
    sameViewportMetrics,
    shouldDismissOnSend,
    topLoadThreshold,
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

test('the chat width menu appears only when the measured pane can exceed Standard', () => {
    const pane = (width, column) => measureViewport(width, 720, false, 1, 1280, column)
    assert.equal(pane(0).canWiden, false)
    assert.equal(pane(360).canWiden, false)
    assert.equal(pane(725).canWiden, true)
    const full = pane(960, 960)
    const room = pane(960, 776)
    assert.equal(full.canWiden, false)
    assert.equal(room.canWiden, true)
    assert.equal(sameViewportMetrics(full, room), false)
    assert.equal(sameViewportMetrics(room, pane(961, 776)), true)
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

test('topLoadThreshold and isNearStart bound trigger zone on normal and short viewports', () => {
    assert.equal(topLoadThreshold(0), 0)
    assert.equal(topLoadThreshold(800), earlierScrollThreshold)
    assert.equal(topLoadThreshold(500), 250)
    assert.equal(topLoadThreshold(200), 120)

    assert.equal(isNearStart(2000, 800, 0), true)
    assert.equal(isNearStart(2000, 800, earlierScrollThreshold), true)
    assert.equal(isNearStart(2000, 800, earlierScrollThreshold + 1), false)
    // Short content that fits inside the viewport never auto-triggers on scroll.
    assert.equal(isNearStart(600, 800, 0), false)
    assert.equal(isNearStart(2000, 0, 0), false)
})

test('infinite scroll triggers only when reading near top and never while following or restoring', () => {
    const { controller } = harness(true)
    const positions = new Map([['a', { y: 0, height: 200 }]])
    controller.onViewportLayout(390, 700, { ready: true, older: false, positions })

    // Initial mount scroll event at offset 0 while following must not trigger earlier load.
    const initial = controller.onScroll({
        contentHeight: 3000,
        viewHeight: 700,
        viewWidth: 390,
        contentOffsetY: 0,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(initial.ignored, false)
    assert.equal(initial.loadEarlier, false)

    // Bookmark restore near top must not auto-trigger before the user scrolls.
    controller.restoreBookmark(
        { first: 'a', width: 390, offset: 50, cursors: [undefined] },
        'a',
        390,
        false,
    )
    const restored = controller.onScroll({
        contentHeight: 3000,
        viewHeight: 700,
        viewWidth: 390,
        contentOffsetY: 50,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(restored.ignored, false)
    assert.equal(restored.loadEarlier, false)

    // User drags up near the top: triggers infinite scroll.
    controller.beginDrag()
    const scrolledMid = controller.onScroll({
        contentHeight: 3000,
        viewHeight: 700,
        viewWidth: 390,
        contentOffsetY: 900,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(scrolledMid.ignored, false)
    assert.equal(scrolledMid.loadEarlier, false)

    const nearTop = controller.onScroll({
        contentHeight: 3000,
        viewHeight: 700,
        viewWidth: 390,
        contentOffsetY: 200,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(nearTop.ignored, false)
    assert.equal(nearTop.loadEarlier, true)
    assert.equal(nearTop.away, true)

    // When no earlier messages exist, never triggers.
    const noEarlier = controller.onScroll({
        contentHeight: 3000,
        viewHeight: 700,
        viewWidth: 390,
        contentOffsetY: 0,
        older: false,
        hasEarlier: false,
        positions,
    })
    assert.equal(noEarlier.ignored, false)
    assert.equal(noEarlier.loadEarlier, false)
})

test('prepend settling prevents runaway cascades on normal and short prepended pages', () => {
    const { controller, advance } = harness(false)
    const positions = new Map([['m50', { y: 20, height: 200 }]])
    controller.onViewportLayout(390, 800, { ready: true, older: false, positions })
    controller.beginDrag()
    controller.onScroll({
        contentHeight: 3000,
        viewHeight: 800,
        viewWidth: 390,
        contentOffsetY: 0,
        older: false,
        hasEarlier: true,
        positions,
    })

    // While prepend is settling, scroll events at the old offset do not double-trigger.
    controller.beginPrepend()
    assert.equal(controller.prependActive, true)
    const duringSettle = controller.onScroll({
        contentHeight: 3000,
        viewHeight: 800,
        viewWidth: 390,
        contentOffsetY: 0,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(duringSettle.ignored, false)
    assert.equal(duringSettle.loadEarlier, false)

    // Short prepended page leaves settled offset at 180 (still <= 320 threshold).
    controller.settlePrepend(180)
    const stillAt180 = controller.onScroll({
        contentHeight: 3180,
        viewHeight: 800,
        viewWidth: 390,
        contentOffsetY: 180,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(stillAt180.ignored, false)
    assert.equal(stillAt180.loadEarlier, false)

    // Scrolling slightly (less than rearm delta) does not cascade yet.
    const tinyUp = controller.onScroll({
        contentHeight: 3180,
        viewHeight: 800,
        viewWidth: 390,
        contentOffsetY: 170,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(tinyUp.ignored, false)
    assert.equal(tinyUp.loadEarlier, false)

    // Continuing to scroll meaningfully upward re-arms and loads the next page.
    const furtherUp = controller.onScroll({
        contentHeight: 3180,
        viewHeight: 800,
        viewWidth: 390,
        contentOffsetY: 150,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(furtherUp.ignored, false)
    assert.equal(furtherUp.loadEarlier, true)

    // Normal full page settles far below threshold (2800px), ready as soon as user scrolls up again.
    controller.beginPrepend()
    controller.settlePrepend(2800)
    advance(350)
    assert.equal(controller.prependActive, false)
    const nextApproach = controller.onScroll({
        contentHeight: 6000,
        viewHeight: 800,
        viewWidth: 390,
        contentOffsetY: 250,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(nextApproach.ignored, false)
    assert.equal(nextApproach.loadEarlier, true)
})

test('scrolling down away from top never triggers earlier load, and programmatic scrolls stay suppressed', () => {
    const { controller, advance } = harness(false)
    const positions = new Map([['a', { y: 0, height: 200 }]])
    controller.onViewportLayout(390, 800, { ready: true, older: false, positions })
    controller.setOffset(40)

    // Scrolling DOWN from 40 -> 180 inside the top 320px zone must not trigger loadEarlier.
    controller.beginDrag()
    const movingDown = controller.onScroll({
        contentHeight: 3000,
        viewHeight: 800,
        viewWidth: 390,
        contentOffsetY: 180,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(movingDown.ignored, false)
    assert.equal(movingDown.loadEarlier, false)

    // Reversing direction UP from 180 -> 120 triggers loadEarlier.
    const movingUp = controller.onScroll({
        contentHeight: 3000,
        viewHeight: 800,
        viewWidth: 390,
        contentOffsetY: 120,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(movingUp.ignored, false)
    assert.equal(movingUp.loadEarlier, true)
    controller.endDrag(0)

    // Programmatic Find landing / quote jump to near top must not trigger loadEarlier.
    controller.setReading(2000)
    controller.beginLanding()
    const duringLanding = controller.onScroll({
        contentHeight: 3000,
        viewHeight: 800,
        viewWidth: 390,
        contentOffsetY: 100,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(duringLanding.ignored, false)
    assert.equal(duringLanding.loadEarlier, false)
    controller.endLanding()

    // Explicit suppression window (e.g. tool collapse / delete) also blocks non-gesture trigger.
    controller.setOffset(500)
    controller.suppressAutoLoad(300)
    const duringShrink = controller.onScroll({
        contentHeight: 2600,
        viewHeight: 800,
        viewWidth: 390,
        contentOffsetY: 150,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(duringShrink.ignored, false)
    assert.equal(duringShrink.loadEarlier, false)
    advance(350)

    // User gesture immediately clears any suppression.
    controller.suppressAutoLoad(400)
    controller.webGesture()
    const userAfterSuppress = controller.onScroll({
        contentHeight: 2600,
        viewHeight: 800,
        viewWidth: 390,
        contentOffsetY: 80,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(userAfterSuppress.ignored, false)
    assert.equal(userAfterSuppress.loadEarlier, true)
})

test('native fallback prepend guards stale in-flight scroll events, avoids double-shift on remount, and ignores streaming growth', () => {
    const { controller, events, advance } = harness(false)
    const positions = new Map([['m51', { y: 40, height: 120 }]])
    controller.onViewportLayout(390, 800, { ready: true, older: false, positions })
    controller.setBodyHeight(2400)
    controller.beginDrag()
    controller.onScroll({
        contentHeight: 2400,
        viewHeight: 800,
        viewWidth: 390,
        contentOffsetY: 100,
        older: false,
        hasEarlier: true,
        positions,
    })

    // Simulate a 50-row prepend that unmounts m51 initially so setBodyHeight runs first.
    controller.beginPrepend({ row: 'm51', y: 40, bodyHeight: 2400 })
    controller.setBodyHeight(6400)
    assert.deepEqual(events, [['offset', 4100]])
    assert.equal(controller.offset, 4100)

    // Stale in-flight scroll event at old pre-shift offset (95px) must NOT overwrite offset or re-trigger.
    const stale = controller.onScroll({
        contentHeight: 6400,
        viewHeight: 800,
        viewWidth: 390,
        contentOffsetY: 95,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(stale.ignored, false)
    assert.equal(stale.loadEarlier, false)
    assert.equal(controller.offset, 4100)

    // Trailing streaming delta below the viewport increases bodyHeight again: must NOT shift scroll again.
    controller.setBodyHeight(6520)
    assert.equal(events.length, 1)

    // When VirtualizedList remounts m51 at actual y = 4120 (+80 over estimate), apply ONLY the +80 diff.
    controller.onCellLayout('m51', { y: 4120, height: 120 })
    assert.deepEqual(events, [
        ['offset', 4100],
        ['offset', 4180],
    ])

    // Echo of scrollToOffset(4180) arrives and clears pendingPrepend without returning userScrolled.
    const echo = controller.onScroll({
        contentHeight: 6520,
        viewHeight: 800,
        viewWidth: 390,
        contentOffsetY: 4180,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(echo.ignored, false)
    assert.equal(echo.userScrolled, false)
    assert.equal(echo.loadEarlier, false)

    // Once prepend window expires, layout changes no longer shift scroll.
    advance(320)
    controller.onCellLayout('m51', { y: 4240, height: 120 })
    assert.equal(events.length, 2)
})

test('web synthetic prepend echo does not extend gesture or flip back to following', () => {
    const { controller } = harness(false)
    const positions = new Map([['m51', { y: 40, height: 120 }]])
    controller.onViewportLayout(390, 800, { ready: true, older: false, positions })
    controller.webGesture()
    controller.beginPrepend()
    controller.settlePrepend(1400, true)

    // Synthetic DOM scroll event fired by list.scrollTop = 1400 must not report userScrolled.
    const echo = controller.onScroll({
        contentHeight: 2220,
        viewHeight: 800,
        viewWidth: 390,
        contentOffsetY: 1400,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(echo.ignored, false)
    assert.equal(echo.userScrolled, false)
    assert.equal(echo.away, true)
    assert.equal(controller.following, false)
})

test('non-gesture upward scroll (scrollbar thumb drag) from following enters reading and loads earlier', () => {
    const { controller } = harness(true)
    const positions = new Map([['a', { y: 0, height: 200 }]])
    controller.onViewportLayout(390, 800, { ready: true, older: false, positions })
    controller.setOffset(2200)

    const dragged = controller.onScroll({
        contentHeight: 3000,
        viewHeight: 800,
        viewWidth: 390,
        contentOffsetY: 150,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(dragged.ignored, false)
    assert.equal(dragged.userScrolled, true)
    assert.equal(dragged.away, true)
    assert.equal(dragged.loadEarlier, true)
    assert.equal(controller.following, false)
})

test('iOS/Android late native shift resyncs rearmBelowOffset instead of stalling at 0', () => {
    const { controller, advance } = harness(false)
    const positions = new Map([['m51', { y: 20, height: 120 }]])
    controller.onViewportLayout(390, 800, { ready: true, older: false, positions })
    controller.setOffset(0)
    controller.beginPrepend()
    // Prepend timer expires before native emits an onScroll, leaving rearmBelowOffset = 0.
    advance(350)

    // User begins scrolling up from actual shifted position (180 -> 150).
    controller.beginDrag()
    const first = controller.onScroll({
        contentHeight: 3180,
        viewHeight: 800,
        viewWidth: 390,
        contentOffsetY: 180,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(first.ignored, false)
    assert.equal(first.loadEarlier, false)
    const second = controller.onScroll({
        contentHeight: 3180,
        viewHeight: 800,
        viewWidth: 390,
        contentOffsetY: 150,
        older: false,
        hasEarlier: true,
        positions,
    })
    assert.equal(second.ignored, false)
    assert.equal(second.loadEarlier, true)
})

test('web capturePrependAnchor and applyPrependAnchor handle virtualized unmount/remount without double-shifting', async () => {
    const { applyPrependAnchor, capturePrependAnchor } = await import('../src/findPlatform.web.ts')
    // Fake DOM scroller with mounted rows controlled by test.
    const rowMap = new Map([
        ['deleted', { top: 10, height: 40 }],
        ['m51', { top: 59, height: 100 }],
    ])
    const makeRow = (id, box) => ({
        getAttribute: (name) => (name === 'data-row' ? id : null),
        getBoundingClientRect: () => ({ top: box.top - scroller.scrollTop, height: box.height }),
    })
    const scroller = {
        scrollTop: 0,
        scrollHeight: 2500,
        getBoundingClientRect: () => ({ top: 0, height: 800 }),
        querySelectorAll: () => Array.from(rowMap.entries()).map(([id, box]) => makeRow(id, box)),
        querySelector: (selector) => {
            const match = /\[data-row="([^"]+)"\]/.exec(selector)
            const id = match?.[1]
            const box = id ? rowMap.get(id) : undefined
            return box ? makeRow(id, box) : null
        },
    }

    // Capture skips evicted/deleted leading row and picks m51.
    const anchor = capturePrependAnchor(scroller, 'm51', new Set(['deleted']))
    assert.deepEqual(anchor, { row: 'm51', y: 59, viewportOffset: 59, located: true, tries: 0 })

    // Pass 1 (useLayoutEffect): 50 rows prepend, VirtualizedList unmounts m51 -> located = false.
    rowMap.delete('m51')
    scroller.scrollHeight = 3750
    const pass1 = applyPrependAnchor(scroller, anchor)
    assert.equal(pass1.located, false)
    assert.equal(pass1.shifted, false)
    assert.equal(scroller.scrollTop, 0)

    // Caller scrolls to estimated offset (2600), VirtualizedList remounts m51 at y = 2710 (viewportTop = 110).
    scroller.scrollTop = 2600
    rowMap.set('m51', { top: 2710, height: 100 })
    const pass2 = applyPrependAnchor(scroller, pass1.next)
    assert.equal(pass2.located, true)
    assert.equal(pass2.shifted, true)
    // Aligns m51 directly to original viewportOffset (59): 2600 + (110 - 59) = 2651.
    assert.equal(scroller.scrollTop, 2651)
    assert.equal(pass2.next.y, 2710)

    // Pass 3 (trailing image growth above m51 adds +40px): shifts by exact +40px without double-shift.
    rowMap.set('m51', { top: 2750, height: 100 })
    const pass3 = applyPrependAnchor(scroller, pass2.next)
    assert.equal(pass3.located, true)
    assert.equal(pass3.shifted, true)
    assert.equal(scroller.scrollTop, 2691)
    assert.equal(pass3.next.y, 2750)

    // Pass 4 (streaming footer delta below viewport): m51's y did not move -> shifted = false.
    scroller.scrollHeight = 6700
    const pass4 = applyPrependAnchor(scroller, pass3.next)
    assert.equal(pass4.located, true)
    assert.equal(pass4.shifted, false)
    assert.equal(scroller.scrollTop, 2691)
})
