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

export type ViewportMetrics = {
    short: boolean
    inline: boolean
    maxHeight: number
    narrow: boolean
}

export function measureViewport(
    width: number,
    height: number,
    runningOrVoice: boolean,
    fontScale: number,
    windowWidth: number,
): ViewportMetrics {
    const { short, inline, maxHeight } = typingLayout(width, height, runningOrVoice, fontScale)
    return { short, inline, maxHeight, narrow: (width || windowWidth) < 420 }
}

export function sameViewportMetrics(a: ViewportMetrics, b: ViewportMetrics) {
    return a.short === b.short && a.inline === b.inline && a.maxHeight === b.maxHeight && a.narrow === b.narrow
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
}

export type ScrollEventInput = {
    contentHeight: number
    viewHeight: number
    viewWidth: number
    contentOffsetY: number
    older: boolean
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
      }

const momentumWatchdogMs = 120
const webGestureMs = 260
const widthReflowWindowMs = 250
const bookmarkRestoreWindowMs = 400
const minMomentumVelocity = 0.05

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

    let cancelSettle: (() => void) | undefined
    let cancelNewest: (() => void) | undefined
    let cancelWatchdog: (() => void) | undefined
    let cancelWebGesture: (() => void) | undefined
    let cancelRestoreWindow: (() => void) | undefined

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

        setBodyHeight(height: number) {
            bodyHeight = height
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
            }
        },

        latest() {
            cancelProgrammatic()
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
            cancelProgrammatic()
        },

        touchEnd() {
            touching = false
            if (!dragging && !momentum && mode === 'following') host.onSettleNeeded?.()
        },

        beginDrag() {
            cancelWatchdog?.()
            cancelWatchdog = undefined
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
            const active = userActive()
            if (active || waitingSeek === 0) offset = Math.max(0, input.contentOffsetY)
            if (active || mode === 'reading') readerOffset = Math.max(0, input.contentOffsetY)
            if (dragging || momentum) {
                const near = !input.older && isNearEnd(input.contentHeight, input.viewHeight, input.contentOffsetY)
                mode = near ? 'following' : 'reading'
                anchor = near ? undefined : anchorAt(input.positions, offset)
                return { ignored: false, userScrolled: true, near, away: !near, offset, anchor }
            }
            return {
                ignored: false,
                userScrolled: false,
                near: mode === 'following',
                away: mode !== 'following',
                offset,
                anchor,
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
        },
    }
}
