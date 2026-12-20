// Calls preempt both recording and playback. A recording and a clip exclude one another
// from the first permission request or load through the last native close.

let calls = 0
let endClip: (() => void) | null = null

// A cancelled permission request or microphone open can still resolve and close the engine.
// No other audio operation may touch the device until that cleanup has run.
let settling = Promise.resolve()

export function queueAudioOpen(open: () => Promise<void>) {
    const opened = settling.then(open)
    settling = opened.catch(() => {})
    return opened
}

/** Stops recording or playback. Returns the release, which is safe to call more than once. */
export async function holdAudioForCall(): Promise<() => void> {
    calls += 1
    endClip?.()
    await settling
    let held = true
    return () => {
        if (!held) return
        held = false
        calls -= 1
    }
}

/** Returns a release function or identifies the current owner. */
export function holdAudioForClip(end: () => void): (() => void) | 'call' | 'busy' {
    if (calls > 0) return 'call'
    if (endClip) return 'busy'
    endClip = end
    return () => {
        if (endClip === end) endClip = null
    }
}
