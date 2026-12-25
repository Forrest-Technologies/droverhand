import type { ScrollView } from 'react-native'
import type { MatchView } from './findLanding'
import { findCommand, type FindPress, type FindShortcuts } from './findShortcuts'

type Box = { top: number; height: number }
type Node = {
    focus: () => void
    isConnected: boolean
    title: string
    scrollTop: number
    clientHeight: number
    scrollHeight: number
    getBoundingClientRect: () => Box
    getClientRects: () => ArrayLike<Box>
    querySelector: (query: string) => Node | null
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
