import { AccessibilityInfo, type ScrollView, type Text } from 'react-native'
import type { MatchView } from './findLanding'
import type { FindShortcuts } from './findShortcuts'

/** The drawn text that holds the current match, and how far into it the match begins. */
export type MatchPlace = { node: React.ComponentRef<typeof Text>; share: number }

export function watchFindKeys(_shortcuts: FindShortcuts) {
    return () => {}
}
export function watchEscape(_close: () => void) {
    return () => {}
}
/** Returns how to put the focus back. It answers false when there is nowhere to go. */
export function holdFocus() {
    return () => true
}
export function tooltip(_node: unknown, _words: string) {}
export function speak(words: string) {
    AccessibilityInfo.announceForAccessibility(words)
}
/** For text that opens in its own scrolling view. Only a browser can be asked for one word's place there. */
export function bringMark(_node: unknown) {}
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
