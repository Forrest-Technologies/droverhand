import type { ScrollView } from 'react-native'
import type { MatchView } from './findLanding'
import { findCommand, type FindPress, type FindShortcuts } from './findShortcuts.ts'

type Box = { top: number; height: number }
type Node = {
    focus: () => void
    isConnected: boolean
    title: string
    scrollTop: number
    clientHeight: number
    scrollHeight: number
    style?: { overflowAnchor?: string }
    getBoundingClientRect: () => Box
    getClientRects: () => ArrayLike<Box>
    getAttribute: (name: string) => string | null
    querySelector: (query: string) => Node | null
    querySelectorAll: (query: string) => ArrayLike<Node>
    scrollIntoView: (place: { block: 'center' | 'nearest'; inline: 'center' | 'nearest' }) => void
}
type Key = FindPress & { defaultPrevented: boolean; preventDefault: () => void }
type Page = {
    addEventListener: (type: 'keydown', listen: (key: Key) => void, capture?: boolean) => void
    removeEventListener: (type: 'keydown', listen: (key: Key) => void, capture?: boolean) => void
    document: Pick<Node, 'querySelector'> & { activeElement: Node | null; body: Node }
}
const page = globalThis as unknown as Page

// A dialog keeps its own keys, and the browser can still search what it shows.
const covered = () => !!page.document.querySelector('[aria-modal="true"]')

/** Takes the browser's find keys while the app has something to do with them. */
export function watchFindKeys(shortcuts: FindShortcuts) {
    return listen(true, key => {
        const command = findCommand(key, shortcuts.open)
        if (command && shortcuts.run(command)) key.preventDefault()
    })
}
export function watchEscape(close: () => void) {
    return listen(false, key => {
        if (key.key === 'Escape' && !key.isComposing && !key.defaultPrevented) close()
    })
}
function listen(capture: boolean, run: (key: Key) => void) {
    const heard = (key: Key) => {
        if (!covered()) run(key)
    }
    page.addEventListener('keydown', heard, capture)
    return () => page.removeEventListener('keydown', heard, capture)
}
/** Only Windows takes Escape before the view with the focus hears of it. */
export function keepEscape() {
    return () => {}
}
/** Returns how to put the focus back. It answers false when there is nowhere to go. */
export function holdFocus() {
    const { activeElement: held, body } = page.document
    return () => {
        if (!held?.isConnected || held === body) return false
        held.focus()
        return true
    }
}
export function tooltip(node: unknown, words: string) {
    if (node) (node as Node).title = words
}
// The find bar holds a polite live region here.
export function speak(_words: string) {}

export function bringMark(node: unknown) {
    (node as Node | null)?.querySelector('[data-find=current]')?.scrollIntoView({ block: 'center', inline: 'center' })
}

type Scroller = React.ComponentRef<typeof ScrollView> | null

// The modal tries to focus the scroll container before its children. Forward
// that focus so its first and last stops are controls even in a short window.
export function focusMenuItem(scroller: Scroller) {
    const list = scroller as unknown as Node | null
    if (list && list === page.document.activeElement) {
        list.querySelector('[tabindex="0"]:not([aria-disabled="true"]), input:enabled')?.focus()
    }
}

// The browser scrolls on Tab but not when resizing clips the focused control.
export function revealFocus(scroller: Scroller) {
    const held = (scroller as unknown as Node | null)?.querySelector(':focus')
    held?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
    return !!held
}

/** Disables browser CSS scroll anchoring on the virtualized list so spacer swaps never nudge scrollTop. */
export function disableScrollAnchoring(scroller: Scroller) {
    const list = scroller as unknown as Node | null
    if (list?.style) list.style.overflowAnchor = 'none'
}

export type PrependAnchor = {
    row: string
    y?: number
    viewportOffset: number
    located: boolean
    tries: number
}

/** Captures the top visible row's exact viewport & content coordinates before prepending older rows. */
export function capturePrependAnchor(
    scroller: Scroller,
    fallbackRow?: string,
    skipIds?: ReadonlySet<string>,
): PrependAnchor | undefined {
    const list = scroller as unknown as Node | null
    if (!list) return
    const listTop = list.getBoundingClientRect().top
    const rows = Array.from(list.querySelectorAll('[data-row]'))
    let chosen: Node | undefined
    for (const row of rows) {
        const rowId = row.getAttribute('data-row')
        if (!rowId || skipIds?.has(rowId)) continue
        const box = row.getBoundingClientRect()
        if (box.height > 0 && box.top + box.height > listTop) {
            chosen = row
            break
        }
    }
    const id = chosen?.getAttribute('data-row') ?? fallbackRow
    if (!id) return
    const target = chosen ?? list.querySelector('[data-row=' + JSON.stringify(id) + ']')
    if (!target) return { row: id, y: undefined, viewportOffset: 0, located: false, tries: 0 }
    const viewportOffset = target.getBoundingClientRect().top - listTop
    const y = viewportOffset + list.scrollTop
    return { row: id, y, viewportOffset, located: true, tries: 0 }
}

/**
 * Synchronously shifts DOM scrollTop after rows are prepended above the anchor row.
 * When VirtualizedList temporarily unmounts the anchor row on a full-page prepend, returns
 * `located: false` so the caller can bring the anchor's index into the render window and then
 * align it directly to `viewportOffset` without double-shifting.
 */
export function applyPrependAnchor(
    scroller: Scroller,
    anchor: PrependAnchor,
): { offset: number; next: PrependAnchor; shifted: boolean; located: boolean } | undefined {
    const list = scroller as unknown as Node | null
    if (!list) return
    const target = list.querySelector('[data-row=' + JSON.stringify(anchor.row) + ']')
    if (!target) {
        return {
            offset: list.scrollTop,
            shifted: false,
            located: false,
            next: { ...anchor, located: false },
        }
    }
    const listTop = list.getBoundingClientRect().top
    const currentViewportTop = target.getBoundingClientRect().top - listTop
    const currentY = currentViewportTop + list.scrollTop
    const delta = anchor.located && anchor.y !== undefined
        ? currentY - anchor.y
        : currentViewportTop - anchor.viewportOffset
    const shifted = Math.abs(delta) > 0.5
    if (shifted) {
        list.scrollTop = Math.max(0, list.scrollTop + delta)
    }
    const nextY = target.getBoundingClientRect().top - listTop + list.scrollTop
    return {
        offset: list.scrollTop,
        shifted,
        located: true,
        next: { ...anchor, y: nextY, located: true },
    }
}

export function measureMatch(scroller: Scroller, _place: unknown, _known: unknown, done: (at?: MatchView) => void) {
    done(measure(scroller, '[data-find=current]', 0.5))
}
export function measureRow(
    scroller: Scroller, id: string, _top: unknown, _known: unknown, done: (at?: MatchView) => void,
) {
    done(measure(scroller, '[data-row=' + JSON.stringify(id) + ']', 0))
}
// Asks the page itself. Layout events here don't say when a row above has moved this one.
function measure(scroller: Scroller, query: string, share: number): MatchView | undefined {
    const list = scroller as unknown as Node | null
    const [line] = Array.from(list?.querySelector(query)?.getClientRects() ?? [])
    if (!list || !line) return
    const { scrollTop: offset, clientHeight: view, scrollHeight: body } = list
    return { offset, view, body, y: line.top + line.height * share - list.getBoundingClientRect().top + offset }
}
