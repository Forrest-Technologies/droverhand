// Finding on a device, where a drawn text is asked for its place through its native view.
import { AccessibilityInfo, type ScrollView, type Text } from 'react-native'
import type { MatchView } from './findLanding'

/** The drawn text that holds the current match, and how far into it the match begins. */
export type MatchPlace = { node: React.ComponentRef<typeof Text>; share: number }

export function speak(words: string) {
    AccessibilityInfo.announceForAccessibility(words)
}
/** For text that opens in its own scrolling view. Only a browser can be asked for one word's place there. */
export function bringMark(_node: unknown) {}
// Native focus is managed by the host. There is no DOM focus query.
export function focusMenuItem(_scroller: unknown) {}
export function revealFocus(_scroller: unknown) {
    return false
}
/** Captured anchor for preserving visual scroll position when prepending earlier messages. */
export type PrependAnchor = {
    row: string
    y?: number
    viewportOffset: number
    located: boolean
    tries: number
}

export function disableScrollAnchoring(_scroller: unknown) {}

export function capturePrependAnchor(
    _scroller: unknown,
    _fallbackRow?: string,
    _skipIds?: ReadonlySet<string>,
): PrependAnchor | undefined {
    return undefined
}

export function applyPrependAnchor(
    _scroller: unknown,
    _anchor: PrependAnchor,
): { offset: number; next: PrependAnchor; shifted: boolean; located: boolean } | undefined {
    return undefined
}

export function measureRow(
    _scroller: unknown, _id: string, top: number | undefined, known: Omit<MatchView, 'y'>, done: (at?: MatchView) => void,
) {
    done(top === undefined ? undefined : { ...known, y: top })
}
// One line of a long block cannot be asked for its place here, so its share of the block stands in.
export function measureMatch(
    scroller: React.ComponentRef<typeof ScrollView> | null,
    place: MatchPlace | undefined,
    known: Omit<MatchView, 'y'>,
    done: (at?: MatchView) => void,
) {
    const list = scroller as unknown as Pick<MatchPlace['node'], 'measureInWindow'> | null
    if (!list || !place) return done()
    list.measureInWindow((_x, top) => place.node.measureInWindow((_left, y, _width, height) =>
        done(height ? { ...known, y: y - top + known.offset + height * place.share } : undefined)))
}
