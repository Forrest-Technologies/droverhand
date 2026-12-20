// A device has one audio engine, so a live call and dictation never hold it together. The call
// wins: dictation is ended before the call touches the engine, and refused until the call lets go.

let calls = 0
let endDictation: (() => void) | null = null

// A cancelled permission request or microphone open can still resolve and close the engine.
// Neither another recording nor a call may touch the device until that cleanup has run.
let settling = Promise.resolve()

export function queueDictationOpen(open: () => Promise<void>, fail: (error: unknown) => void) {
    settling = settling.then(open).catch(fail)
}

/** Ends any dictation. Returns the release, which is safe to call more than once. */
export async function holdAudioForCall(): Promise<() => void> {
    calls += 1
    endDictation?.()
    await settling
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
