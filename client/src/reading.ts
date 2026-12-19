// Only a page cursor and a visual position live in memory. Workspace owns the map.
export type ReadingPosition = {
    anchor?: Anchor
    first: string
    offset: number
    width: number
    cursors: (string | undefined)[]
}
export function remember(
    places: Map<string, ReadingPosition>,
    thread: string,
    value: ReadingPosition | undefined,
) {
    places.delete(thread)
    if (!value) return
    if (places.size >= 24) places.delete(places.keys().next().value!)
    places.set(thread, value)
}
export function canRestore(position: ReadingPosition, first: string | undefined, width: number) {
    return first === position.first && width === position.width
}
export function isNearEnd(height: number, viewport: number, offset: number) {
    return viewport > 0 && height - viewport - Math.max(0, offset) < 66
}
export function refreshOnReturn(previous: string, current: string, ready: boolean, sending: boolean) {
    return previous === 'background' && current === 'active' && ready && !sending
}

// Measure the actual chat, after the keyboard guide and safe area have taken
// their space. Screen orientation alone misses split keyboards and windowing.
export function typingLayout(width: number, height: number, running: boolean, fontScale: number) {
    const short = height > 0 && height <= 435
    const room = running ? 240 * Math.max(1, fontScale) : 156
    // A portrait field needs the full width to keep a wrapped draft legible.
    const inline = short && (height <= 305 || width >= 485) && width >= room + 170
    return { short, inline, maxHeight: short ? (height <= 290 ? 52 : 72) : 125 }
}

export type LineBox = { y: number; height: number }
export type Anchor = { id: string; progress: number }
export function anchorAt(rows: ReadonlyMap<string, LineBox>, offset: number): Anchor | undefined {
    let top = Infinity
    let anchor: Anchor | undefined
    for (const [id, { y, height }] of rows) {
        if (height <= 0 || offset >= y + height || y >= top) continue
        top = y
        // Negative values represent the spacing immediately above a row in points.
        anchor = { id, progress: offset < y ? offset - y : (offset - y) / height }
    }
    return anchor
}
export function restoreAnchor(anchor: Anchor, row: LineBox) {
    return Math.max(0, row.y + (anchor.progress < 0 ? anchor.progress : row.height * anchor.progress))
}

// Synchronous layout counterpart of Drover.Ui.Chat.ReplyViewport.RestAt.
// Waiting for a round trip on every content-size change would move the list past the first line.
export function replyRest(
    offset: number,
    replyTop: number,
    scrollableHeight: number,
    followLatest: boolean,
) {
    const forget = offset - replyTop > 2
    return {
        forget,
        rest:
            !followLatest && !forget && replyTop >= 0 && replyTop <= scrollableHeight
                ? replyTop
                : undefined,
    }
}
