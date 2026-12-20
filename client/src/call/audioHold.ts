// A device has one audio engine, so a live call and dictation never hold it together. The call
// wins: dictation is ended before the call touches the engine, and refused until the call lets go.

let calls = 0
let endDictation: (() => void) | null = null

/** Ends any dictation. Returns the release, which is safe to call more than once. */
export function holdAudioForCall(): () => void {
    calls += 1
    endDictation?.()
    let held = true
    return () => {
        if (!held) return
        held = false
        calls -= 1
    }
}

/** Null while a call or another recording holds the engine. */
export function holdAudioForDictation(end: () => void): (() => void) | null {
    if (calls > 0 || endDictation) return null
    endDictation = end
    return () => {
        if (endDictation === end) endDictation = null
    }
}
