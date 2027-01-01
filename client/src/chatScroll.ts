// Scroll and viewport mechanics for the chat transcript. Kept framework-free so every
// transition (iOS drag/momentum edge cases, PauseAtStart, width reflow, bookmarks) is unit tested.
import {
    anchorAt,
    canRestore,
    isNearEnd,
    replyRest,
    restoreAnchor,
    typingLayout,
    type Anchor,
    type LineBox,
    type ReadingPosition,
} from './reading.ts'
import { standardColumn } from './typing.ts'

export type ViewportMetrics = {
    short: boolean
    inline: boolean
    maxHeight: number
    narrow: boolean
    canWiden: boolean
}

export function measureViewport(
    width: number,
    height: number,
    runningOrVoice: boolean,
    fontScale: number,
    windowWidth: number,
    column = standardColumn,
): ViewportMetrics {
    const { short, inline, maxHeight } = typingLayout(width, height, runningOrVoice, fontScale)
    return { short, inline, maxHeight, narrow: (width || windowWidth) < 420, canWiden: width > column }
}

export function sameViewportMetrics(a: ViewportMetrics, b: ViewportMetrics) {
    return a.short === b.short && a.inline === b.inline && a.maxHeight === b.maxHeight &&
        a.narrow === b.narrow && a.canWiden === b.canWiden
}

/** Whether soft keyboard dismissal should run on this platform. Desktop and Catalyst keep focus. */
export function isTouchKeyboardPlatform(os: string, isMacCatalyst?: boolean) {
    return (os === 'ios' && !isMacCatalyst) || os === 'android'
}

/** On touch mobile, button sends collapse the soft keyboard; hardware keyboard Return keeps typing flow. */
export function shouldDismissOnSend(os: string, isMacCatalyst: boolean | undefined, fromHardwareKey: boolean) {
    return isTouchKeyboardPlatform(os, isMacCatalyst) && !fromHardwareKey
}

/**
 * Exact content-coordinate top of the live streaming reply. Measuring the footer container height
 * and the reply's y inside it stays accurate even when cards, approvals, or notices sit below it.
 */
export function replyTopOffset(
    bodyHeight: number,
    footerHeight: number,
    replyY: number,
    replyHeight: number,
    paddingBottom: number,
) {
    if (footerHeight > 0) return Math.max(0, bodyHeight - footerHeight - paddingBottom + replyY)
    return Math.max(0, bodyHeight - replyHeight - paddingBottom)
}

export type ScrollMode = 'following' | 'reading'

export type RestoreTarget =
    | { kind: 'anchor'; anchor: Anchor }
    | { kind: 'offset'; offset: number }

export type SettleContext = {
    older: boolean
    run?: string
    reply?: { id: string; height: number; y: number }
    footerHeight: number
    pastStart?: string
    reading: 'PauseAtStart' | 'FollowLatest'
    approval: boolean
    paddingBottom: number
    onPastStart: (run: string) => void
    onAway: (away: boolean) => void
}

export type ScrollHost = {
    frame: (run: () => void) => () => void
    after: (ms: number, run: () => void) => () => void
    scrollToEnd: () => void
    scrollToOffset: (offset: number) => void
    onInterrupt?: () => void
    onSettleNeeded?: () => void
    onPrependSettled?: () => void
}

export type ScrollEventInput = {
    contentHeight: number
    viewHeight: number
    viewWidth: number
    contentOffsetY: number
    older: boolean
    hasEarlier?: boolean
    positions: ReadonlyMap<string, LineBox>
}

export type ScrollEventResult =
    | { ignored: true }
    | {
          ignored: false
          userScrolled: boolean
          near: boolean
          away: boolean
          offset: number
          anchor?: Anchor
          loadEarlier: boolean
      }

export type PrependTarget = {
    row: string
    y?: number
    bodyHeight: number
    bodyApplied?: boolean
}

/** Distance from the top of the transcript within which scrolling up prefetches earlier messages. */
export const earlierScrollThreshold = 320

export function topLoadThreshold(viewport: number) {
    if (viewport <= 0) return 0
    return Math.min(earlierScrollThreshold, Math.max(120, Math.round(viewport * 0.5)))
}

export function isNearStart(contentHeight: number, viewport: number, offset: number) {
    const threshold = topLoadThreshold(viewport)
    return threshold > 0 && contentHeight > viewport && Math.max(0, offset) <= threshold
}

const momentumWatchdogMs = 120
const webGestureMs = 260
const widthReflowWindowMs = 250
const bookmarkRestoreWindowMs = 400
const prependWindowMs = 300
const minMomentumVelocity = 0.05
const rearmScrollDelta = 16

/**
 * Coordinates transcript scrolling without continuous Cell.onLayout loops or wedged iOS drag flags.
 *
 * Rules:
 * 1. User touch/drag immediately cancels any queued programmatic scroll or landing loop.
 * 2. A momentum-start watchdog clears `dragging` if iOS reports non-zero lift velocity without
 *    entering deceleration (e.g. rubber-band bounce or cancelled drag).
 * 3. Anchor restoration is strictly one-shot (armed only on initial bookmark or genuine width change),
 *    never permanently armed during normal reading or vertical keyboard resizes.
 */
export function createScrollController(host: ScrollHost, initialFollowing = true) {
    let mode: ScrollMode = initialFollowing ? 'following' : 'reading'
    let touching = false
    let dragging = false
    let momentum = false
    let dragWidth = 0
    let listWidth = 0
    let listHeight = 0
    let bodyHeight = 0
    let offset = 0
    let readerOffset = 0
    let anchor: Anchor | undefined
    let restoreTarget: RestoreTarget | undefined
    let waitingSeek = 0
    let prependActive = false
    let prependSettling = false
    let prependTarget: PrependTarget | undefined
    let pendingPrepend: { from: number; to: number } | undefined
    let echoPrependOffset: number | undefined
    let rearmBelowOffset: number | undefined
    let landingActive = false
    let autoLoadSuppressed = false
    let scrollToEndGuard = false

    let cancelSettle: (() => void) | undefined
    let cancelNewest: (() => void) | undefined
    let cancelWatchdog: (() => void) | undefined
    let cancelWebGesture: (() => void) | undefined
    let cancelRestoreWindow: (() => void) | undefined
    let cancelPrependWindow: (() => void) | undefined
    let cancelSuppressWindow: (() => void) | undefined
    let cancelEndGuard: (() => void) | undefined
    let cancelEchoGuard: (() => void) | undefined

    function clearTimers() {
        cancelSettle?.()
        cancelSettle = undefined
        cancelNewest?.()
        cancelNewest = undefined
        cancelWatchdog?.()
        cancelWatchdog = undefined
        cancelWebGesture?.()
        cancelWebGesture = undefined
        cancelRestoreWindow?.()
        cancelRestoreWindow = undefined
        cancelPrependWindow?.()
        cancelPrependWindow = undefined
        cancelSuppressWindow?.()
        cancelSuppressWindow = undefined
        cancelEndGuard?.()
        cancelEndGuard = undefined
        cancelEchoGuard?.()
        cancelEchoGuard = undefined
    }

    function updateRearm(settledOffset: number) {
        const threshold = listHeight > 0 ? topLoadThreshold(listHeight) : earlierScrollThreshold
        rearmBelowOffset = settledOffset <= threshold ? settledOffset : undefined
    }

    function cancelPrepend() {
        cancelPrependWindow?.()
        cancelPrependWindow = undefined
        cancelEchoGuard?.()
        cancelEchoGuard = undefined
        prependActive = false
        prependSettling = false
        prependTarget = undefined
        pendingPrepend = undefined
        echoPrependOffset = undefined
        rearmBelowOffset = undefined
    }

    function clearAutoLoadSuppression() {
        cancelSuppressWindow?.()
        cancelSuppressWindow = undefined
        autoLoadSuppressed = false
        landingActive = false
    }

    function suppressAutoLoad(durationMs = 350) {
        cancelSuppressWindow?.()
        autoLoadSuppressed = true
        cancelSuppressWindow = host.after(durationMs, () => {
            cancelSuppressWindow = undefined
            autoLoadSuppressed = false
        })
    }

    function applyPrependOffset(nextOffset: number) {
        const from = offset
        const clamped = Math.max(0, nextOffset)
        offset = clamped
        readerOffset = clamped
        pendingPrepend = { from, to: clamped }
        prependSettling = true
        updateRearm(clamped)
        host.scrollToOffset(clamped)
        host.onPrependSettled?.()
    }

    function disarmRestore() {
        cancelRestoreWindow?.()
        cancelRestoreWindow = undefined
        restoreTarget = undefined
    }

    function armRestore(target: RestoreTarget, durationMs: number) {
        disarmRestore()
        restoreTarget = target
        cancelRestoreWindow = host.after(durationMs, () => {
            cancelRestoreWindow = undefined
            restoreTarget = undefined
        })
    }

    function userActive() {
        return touching || dragging || momentum
    }

    function cancelProgrammatic() {
        cancelSettle?.()
        cancelSettle = undefined
        cancelNewest?.()
        cancelNewest = undefined
        disarmRestore()
        host.onInterrupt?.()
    }

    function finishGesture() {
        cancelWatchdog?.()
        cancelWatchdog = undefined
        cancelWebGesture?.()
        cancelWebGesture = undefined
        dragging = false
        momentum = false
        touching = false
        if (mode === 'following') host.onSettleNeeded?.()
    }

    function seek(y: number) {
        const clamped = Math.max(0, y)
        offset = clamped
        readerOffset = clamped
        waitingSeek++
        host.frame(() => {
            waitingSeek = Math.max(0, waitingSeek - 1)
            if (mode === 'reading' && !userActive()) host.scrollToOffset(clamped)
        })
    }

    function scrollToNewest() {
        if (mode !== 'following' || userActive()) return
        cancelEndGuard?.()
        scrollToEndGuard = true
        cancelEndGuard = host.after(120, () => {
            cancelEndGuard = undefined
            scrollToEndGuard = false
        })
        host.scrollToEnd()
    }

    return {
        get mode() {
            return mode
        },
        get following() {
            return mode === 'following'
        },
        get dragging() {
            return dragging
        },
        get userActive() {
            return userActive()
        },
        get offset() {
            return offset
        },
        get readerOffset() {
            return readerOffset
        },
        get anchor() {
            return anchor
        },
        get restoreTarget() {
            return restoreTarget
        },
        get listWidth() {
            return listWidth
        },
        get listHeight() {
            return listHeight
        },
        get bodyHeight() {
            return bodyHeight
        },
        get prependActive() {
            return prependActive
        },

        setBodyHeight(height: number) {
            if (prependTarget && !prependTarget.bodyApplied && height > prependTarget.bodyHeight + 0.5) {
                const delta = height - prependTarget.bodyHeight
                prependTarget.bodyHeight = height
                prependTarget.bodyApplied = true
                if (prependTarget.y !== undefined) prependTarget.y += delta
                applyPrependOffset(offset + delta)
            }
            bodyHeight = height
        },

        beginPrepend(target?: PrependTarget) {
            cancelPrependWindow?.()
            cancelEchoGuard?.()
            cancelEchoGuard = undefined
            prependActive = true
            prependSettling = true
            pendingPrepend = undefined
            echoPrependOffset = undefined
            prependTarget = target ? { ...target } : undefined
            cancelPrependWindow = host.after(prependWindowMs, () => {
                cancelPrependWindow = undefined
                prependActive = false
                prependSettling = false
                prependTarget = undefined
                pendingPrepend = undefined
                updateRearm(offset)
                host.onPrependSettled?.()
            })
        },

        settlePrepend(settledOffset: number, shifted = false) {
            const clamped = Math.max(0, settledOffset)
            offset = clamped
            readerOffset = clamped
            prependSettling = false
            pendingPrepend = undefined
            if (shifted) {
                cancelEchoGuard?.()
                echoPrependOffset = clamped
                cancelEchoGuard = host.frame(() => {
                    cancelEchoGuard = undefined
                    echoPrependOffset = undefined
                })
            }
            updateRearm(clamped)
            host.onPrependSettled?.()
        },

        cancelPrepend,
        suppressAutoLoad,

        beginLanding() {
            landingActive = true
        },

        endLanding() {
            landingActive = false
        },

        setOffset(y: number) {
            const clamped = Math.max(0, y)
            offset = clamped
            readerOffset = clamped
        },

        setAnchor(next: Anchor | undefined) {
            anchor = next
        },

        setReading(nextOffset?: number) {
            cancelProgrammatic()
            cancelPrepend()
            suppressAutoLoad(400)
            mode = 'reading'
            dragging = false
            momentum = false
            touching = false
            anchor = undefined
            if (nextOffset !== undefined) {
                const clamped = Math.max(0, nextOffset)
                offset = clamped
                readerOffset = clamped
            }
        },

        setFollowing(next: boolean) {
            mode = next ? 'following' : 'reading'
            if (next) {
                anchor = undefined
                disarmRestore()
                cancelPrepend()
            }
        },

        latest() {
            cancelProgrammatic()
            cancelPrepend()
            cancelWatchdog?.()
            cancelWatchdog = undefined
            cancelWebGesture?.()
            cancelWebGesture = undefined
            offset = 0
            readerOffset = 0
            anchor = undefined
            mode = 'following'
            touching = false
            dragging = false
            momentum = false
            cancelNewest = host.frame(() => {
                cancelNewest = undefined
                scrollToNewest()
            })
        },

        seek,

        touchStart() {
            touching = true
            dragWidth = listWidth
            clearAutoLoadSuppression()
            cancelProgrammatic()
        },

        touchEnd() {
            touching = false
            if (!dragging && !momentum && mode === 'following') host.onSettleNeeded?.()
        },

        beginDrag() {
            cancelWatchdog?.()
            cancelWatchdog = undefined
            clearAutoLoadSuppression()
            touching = true
            dragging = true
            momentum = false
            dragWidth = listWidth
            mode = 'reading'
            cancelProgrammatic()
        },

        endDrag(velocityY?: number) {
            touching = false
            if (!velocityY || Math.abs(velocityY) < minMomentumVelocity) {
                finishGesture()
                return
            }
            cancelWatchdog?.()
            cancelWatchdog = host.after(momentumWatchdogMs, () => {
                cancelWatchdog = undefined
                if (!momentum && !touching) finishGesture()
            })
        },

        momentumBegin() {
            cancelWatchdog?.()
            cancelWatchdog = undefined
            momentum = true
            dragging = true
        },

        momentumEnd() {
            finishGesture()
        },

        webGesture() {
            clearAutoLoadSuppression()
            dragging = true
            dragWidth = listWidth
            cancelProgrammatic()
            cancelWebGesture?.()
            cancelWebGesture = host.after(webGestureMs, () => {
                cancelWebGesture = undefined
                finishGesture()
            })
        },

        onScroll(input: ScrollEventInput): ScrollEventResult {
            if (input.viewHeight <= 0) return { ignored: true }
            // A width resize can clamp the old offset before React sees the new dimensions.
            if (
                (dragging || momentum) &&
                dragWidth > 0 &&
                Math.abs(input.viewWidth - dragWidth) > 1
            ) {
                dragging = false
                momentum = false
                return { ignored: true }
            }
            const prevOffset = offset
            const clamped = Math.max(0, input.contentOffsetY)
            const threshold = topLoadThreshold(input.viewHeight)

            // Ignore the synthetic scroll event echoed right after web DOM prepend anchoring.
            if (echoPrependOffset !== undefined) {
                const echoed = Math.abs(clamped - echoPrependOffset) <= 2
                cancelEchoGuard?.()
                cancelEchoGuard = undefined
                echoPrependOffset = undefined
                if (echoed) {
                    offset = clamped
                    readerOffset = clamped
                    anchor = anchorAt(input.positions, offset)
                    return {
                        ignored: false,
                        userScrolled: false,
                        near: false,
                        away: true,
                        offset,
                        anchor,
                        loadEarlier: false,
                    }
                }
            }

            // Guard against stale in-flight native scroll events while scrollToOffset crosses the bridge.
            if (pendingPrepend) {
                const distToTarget = Math.abs(clamped - pendingPrepend.to)
                const distToOld = Math.abs(clamped - pendingPrepend.from)
                if (distToTarget > 4 && distToOld < distToTarget) {
                    return {
                        ignored: false,
                        userScrolled: false,
                        near: false,
                        away: true,
                        offset,
                        anchor,
                        loadEarlier: false,
                    }
                }
                pendingPrepend = undefined
                prependSettling = false
                offset = clamped
                readerOffset = clamped
                anchor = anchorAt(input.positions, offset)
                updateRearm(clamped)
                if (distToTarget <= 4) {
                    return {
                        ignored: false,
                        userScrolled: false,
                        near: false,
                        away: true,
                        offset,
                        anchor,
                        loadEarlier: false,
                    }
                }
            }

            const active = userActive()
            if (active || waitingSeek === 0) offset = clamped
            if (active || mode === 'reading') readerOffset = clamped

            if (prependSettling && clamped > prevOffset + 1) {
                prependSettling = false
                rearmBelowOffset = clamped <= threshold ? clamped : undefined
                host.onPrependSettled?.()
            } else if (rearmBelowOffset !== undefined && clamped > rearmBelowOffset + 1) {
                // Re-sync if a native maintainVisibleContentPosition shift arrived after the settle timer.
                rearmBelowOffset = clamped <= threshold ? clamped : undefined
            }
            if (clamped > threshold) rearmBelowOffset = undefined

            const movingUp = clamped < prevOffset - 0.5
            const canLoadAt =
                rearmBelowOffset === undefined ||
                clamped < rearmBelowOffset - rearmScrollDelta ||
                (movingUp && clamped <= 2)
            const nearStart = isNearStart(input.contentHeight, input.viewHeight, clamped)

            if (dragging || momentum) {
                const near = !input.older && isNearEnd(input.contentHeight, input.viewHeight, input.contentOffsetY)
                mode = near ? 'following' : 'reading'
                anchor = near ? undefined : anchorAt(input.positions, offset)
                const upwardIntent = movingUp || (clamped <= 2 && prevOffset <= 2)
                const allowAtTop = !near || (movingUp && clamped <= 2 && input.contentHeight > input.viewHeight)
                const loadEarlier =
                    !!input.hasEarlier &&
                    !prependSettling &&
                    allowAtTop &&
                    upwardIntent &&
                    canLoadAt &&
                    nearStart
                return { ignored: false, userScrolled: true, near, away: !near, offset, anchor, loadEarlier }
            }

            const programmatic =
                waitingSeek > 0 || !!restoreTarget || landingActive || autoLoadSuppressed || scrollToEndGuard
            // Non-gesture upward scroll (e.g. OS scrollbar thumb drag or Linux) transitions to reading.
            if (
                mode === 'following' &&
                !programmatic &&
                movingUp &&
                !input.older &&
                !isNearEnd(input.contentHeight, input.viewHeight, clamped)
            ) {
                mode = 'reading'
                anchor = anchorAt(input.positions, offset)
                const loadEarlier = !!input.hasEarlier && !prependSettling && canLoadAt && nearStart
                return { ignored: false, userScrolled: true, near: false, away: true, offset, anchor, loadEarlier }
            }

            const near = mode === 'following'
            if (mode === 'reading') anchor = anchorAt(input.positions, offset)
            const loadEarlier =
                !!input.hasEarlier &&
                !prependSettling &&
                mode === 'reading' &&
                !programmatic &&
                movingUp &&
                canLoadAt &&
                nearStart
            return {
                ignored: false,
                userScrolled: false,
                near,
                away: !near,
                offset,
                anchor,
                loadEarlier,
            }
        },

        onViewportLayout(
            nextWidth: number,
            nextHeight: number,
            state: { ready: boolean; older: boolean; match?: string; positions: ReadonlyMap<string, LineBox> },
        ) {
            // Hidden containers (e.g. display: 'none' under FilePreview or expandedCall) report 0x0.
            if (nextWidth <= 0 || nextHeight <= 0) return
            const widthChanged = listWidth > 0 && Math.abs(nextWidth - listWidth) > 1
            listWidth = nextWidth
            listHeight = nextHeight
            if (!state.ready) return
            if (widthChanged) {
                cancelWatchdog?.()
                cancelWatchdog = undefined
                cancelWebGesture?.()
                cancelWebGesture = undefined
                touching = false
                dragging = false
                momentum = false
                if (!state.older && mode === 'following') {
                    host.onSettleNeeded?.()
                } else if (!state.match && offset > 0) {
                    const target: RestoreTarget = anchor
                        ? { kind: 'anchor', anchor }
                        : { kind: 'offset', offset }
                    armRestore(target, widthReflowWindowMs)
                    const box = anchor && state.positions.get(anchor.id)
                    seek(anchor && box ? restoreAnchor(anchor, box) : offset)
                }
                return
            }
            // Vertical-only resize (keyboard open/close, composer grow/shrink): keep pinned if
            // following, otherwise leave native scroll position alone.
            if (!state.older && mode === 'following' && !userActive()) {
                host.onSettleNeeded?.()
            }
        },

        onCellLayout(id: string, box: LineBox) {
            if (prependTarget && prependTarget.row === id) {
                prependTarget.bodyApplied = true
                if (prependTarget.y !== undefined) {
                    const delta = box.y - prependTarget.y
                    prependTarget.y = box.y
                    if (Math.abs(delta) > 0.5) applyPrependOffset(offset + delta)
                } else {
                    prependTarget.y = box.y
                }
                return
            }
            if (
                restoreTarget?.kind === 'anchor' &&
                restoreTarget.anchor.id === id &&
                mode === 'reading' &&
                !userActive()
            ) {
                seek(restoreAnchor(restoreTarget.anchor, box))
            }
        },

        restoreBookmark(
            saved: ReadingPosition,
            firstId: string | undefined,
            width: number,
            hasAnchorRow: boolean,
        ): 'anchor' | 'offset' | 'none' {
            if (saved.anchor && hasAnchorRow) {
                mode = 'reading'
                anchor = saved.anchor
                armRestore({ kind: 'anchor', anchor: saved.anchor }, bookmarkRestoreWindowMs)
                seek(saved.offset)
                return 'anchor'
            }
            if (canRestore(saved, firstId, width)) {
                mode = 'reading'
                anchor = undefined
                armRestore({ kind: 'offset', offset: saved.offset }, bookmarkRestoreWindowMs)
                seek(saved.offset)
                return 'offset'
            }
            return 'none'
        },

        settle(ctx: SettleContext) {
            cancelSettle?.()
            cancelSettle = host.frame(() => {
                cancelSettle = undefined
                if (mode !== 'following' || userActive() || ctx.older) return
                const reply = ctx.reply
                if (
                    ctx.run &&
                    reply?.id === ctx.run &&
                    ctx.pastStart !== ctx.run &&
                    ctx.reading === 'PauseAtStart' &&
                    listHeight > 0 &&
                    !ctx.approval
                ) {
                    const top = replyTopOffset(
                        bodyHeight,
                        ctx.footerHeight,
                        reply.y,
                        reply.height,
                        ctx.paddingBottom,
                    )
                    const { forget, rest } = replyRest(
                        readerOffset,
                        top,
                        bodyHeight - listHeight,
                        false,
                    )
                    if (forget) ctx.onPastStart(ctx.run)
                    if (rest !== undefined) {
                        mode = 'reading'
                        ctx.onAway(true)
                        seek(rest)
                        return
                    }
                }
                scrollToNewest()
            })
        },

        resetWidthGesture() {
            cancelWebGesture?.()
            cancelWebGesture = undefined
            cancelWatchdog?.()
            cancelWatchdog = undefined
            dragging = false
            momentum = false
            touching = false
        },

        dispose() {
            clearTimers()
            restoreTarget = undefined
            prependActive = false
            prependSettling = false
            prependTarget = undefined
            pendingPrepend = undefined
            echoPrependOffset = undefined
            rearmBelowOffset = undefined
            landingActive = false
            autoLoadSuppressed = false
            scrollToEndGuard = false
        },
    }
}
