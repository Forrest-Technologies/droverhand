import type { ScreenInput } from './screenAccess'

export type Key = { key: string; ctrlKey?: boolean; altKey?: boolean; shiftKey?: boolean; metaKey?: boolean }

const terminal: Record<string, string> = {
    Enter: '\r', Escape: '\x1b', Backspace: '\x7f', Tab: '\t',
    ArrowUp: '\x1b[A', ArrowDown: '\x1b[B', ArrowRight: '\x1b[C', ArrowLeft: '\x1b[D',
    Home: '\x1b[H', End: '\x1b[F', Insert: '\x1b[2~', Delete: '\x1b[3~',
    PageUp: '\x1b[5~', PageDown: '\x1b[6~',
    F1: '\x1bOP', F2: '\x1bOQ', F3: '\x1bOR', F4: '\x1bOS',
    F5: '\x1b[15~', F6: '\x1b[17~', F7: '\x1b[18~', F8: '\x1b[19~',
    F9: '\x1b[20~', F10: '\x1b[21~', F11: '\x1b[23~', F12: '\x1b[24~',
}

export function terminalKey({ key, ctrlKey, altKey, shiftKey }: Key) {
    if (ctrlKey && /^[a-z@-_]$/i.test(key)) return String.fromCharCode(key.toUpperCase().charCodeAt(0) & 31)
    if (ctrlKey && key === ' ') return '\0'
    if (shiftKey && key === 'Tab') return '\x1b[Z'
    const text = Object.hasOwn(terminal, key) ? terminal[key] : [...key].length === 1 ? key : undefined
    return text && altKey ? '\x1b' + text : text
}

export function screenKey({ key, ctrlKey, altKey, shiftKey, metaKey }: Key): ScreenInput | undefined {
    if (!ctrlKey && !altKey && !metaKey && [...key].length === 1) return { kind: 'type', text: key }
    const name = key.replace(/^Arrow/, '').replace(/^Page/, 'page_').toLowerCase()
    if (!Object.hasOwn(terminal, key) && !/^[a-z0-9 ]$/.test(name)) return
    const keys = [ctrlKey && 'ctrl', altKey && 'alt', shiftKey && 'shift', metaKey && 'super',
        name === ' ' ? 'space' : name].filter((item): item is string => !!item)
    return { kind: 'key', keys }
}
