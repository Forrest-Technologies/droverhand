import { NativeEventEmitter, TextInput } from 'react-native'
import { findCommand, type FindPress, type FindShortcuts } from './findShortcuts'
import { escapeKey, findKeys, keyOf } from './windowsKeys'
import { windowsModule } from './windowsNative'

export * from './findNative'

const native = windowsModule<{ watchKeys(keys: readonly number[]): void }>('Drover')
const watched = new Set<readonly number[]>()

/** React Native for Windows tells only the view with the focus about a key, and a text field keeps most of them. */
function watch(keys: readonly number[], run: (key: FindPress) => void) {
    const presses = new NativeEventEmitter().addListener('droverShortcut', (key) => {
        if (keys.includes(key as number)) run(keyOf(key as number))
    })
    watched.add(keys)
    tell()
    return () => {
        presses.remove()
        watched.delete(keys)
        tell()
    }
}

function tell() {
    native.watchKeys([...watched].flat().filter(key => !keeping || key !== escapeKey))
}

let keeping = 0
/** Leaves Escape to the view with the focus until the returned function is called. */
export function keepEscape() {
    keeping++
    tell()
    return () => {
        keeping--
        tell()
    }
}

export function watchFindKeys(shortcuts: FindShortcuts) {
    return watch(findKeys, (key) => {
        const command = findCommand(key, shortcuts.open)
        if (command) shortcuts.run(command)
    })
}
export function watchEscape(close: () => void) {
    return watch([escapeKey], close)
}
/** Returns how to put the focus back into the field that had it. It answers false when no field had it. */
export function holdFocus() {
    const field = TextInput.State.currentlyFocusedInput()
    return () => {
        // Leaving the screen can have taken the field with it.
        if (!field || !TextInput.State.isTextInput(field)) return false
        field.focus()
        return true
    }
}
export function tooltip(_node: unknown, _words: string) {}
