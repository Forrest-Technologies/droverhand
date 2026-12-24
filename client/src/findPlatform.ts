import type { FindShortcuts } from './findShortcuts'

export * from './findNative'

export function watchFindKeys(_shortcuts: FindShortcuts) {
    return () => {}
}
export function watchEscape(_close: () => void) {
    return () => {}
}
/** Only Windows takes Escape before the view with the focus hears of it. */
export function keepEscape() {
    return () => {}
}
/** Returns how to put the focus back. It answers false when there is nowhere to go. */
export function holdFocus() {
    return () => true
}
export function tooltip(_node: unknown, _words: string) {}
