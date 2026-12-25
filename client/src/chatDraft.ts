// Coalesced, debounced persistence for conversation drafts and parts.
// Keeps fast typing from queueing dozens of serial Keychain/storage writes behind `send()`.

export type DraftSaverHost = {
    after: (ms: number, run: () => void) => () => void
    saveText: (text: string) => Promise<void>
    saveParts: (encoded: string) => Promise<void>
    onTextResult: (ok: boolean) => void
    onPartsResult: (ok: boolean) => void
    textDelayMs?: number
    partsDelayMs?: number
}

/**
 * While editing, keeps at most one draft write and one parts write in flight,
 * coalescing rapid edits and allowing `send()` to cancel unsent timers immediately.
 */
export function createDraftSaver(host: DraftSaverHost) {
    const textDelay = host.textDelayMs ?? 150
    const partsDelay = host.partsDelayMs ?? 0

    let textDirty = false
    let textValue = ''
    let textSaving = false
    let cancelTextTimer: (() => void) | undefined

    let partsDirty = false
    let partsValue = ''
    let partsSaving = false
    let cancelPartsTimer: (() => void) | undefined

    let disposed = false

    function drainText() {
        if (disposed || textSaving || !textDirty) return
        const value = textValue
        textDirty = false
        textSaving = true
        void host
            .saveText(value)
            .then(
                () => {
                    if (!disposed) host.onTextResult(true)
                },
                () => {
                    if (!disposed) host.onTextResult(false)
                },
            )
            .finally(() => {
                textSaving = false
                if (!disposed && textDirty && !cancelTextTimer) drainText()
            })
    }

    function drainParts() {
        if (disposed || partsSaving || !partsDirty) return
        const value = partsValue
        partsDirty = false
        partsSaving = true
        void host
            .saveParts(value)
            .then(
                () => {
                    if (!disposed) host.onPartsResult(true)
                },
                () => {
                    if (!disposed) host.onPartsResult(false)
                },
            )
            .finally(() => {
                partsSaving = false
                if (!disposed && partsDirty && !cancelPartsTimer) drainParts()
            })
    }

    return {
        scheduleText(text: string) {
            if (disposed) return
            textValue = text
            textDirty = true
            cancelTextTimer?.()
            cancelTextTimer = undefined
            if (textDelay <= 0) {
                drainText()
                return
            }
            cancelTextTimer = host.after(textDelay, () => {
                cancelTextTimer = undefined
                drainText()
            })
        },

        scheduleParts(encoded: string) {
            if (disposed) return
            partsValue = encoded
            partsDirty = true
            cancelPartsTimer?.()
            cancelPartsTimer = undefined
            if (partsDelay <= 0) {
                drainParts()
                return
            }
            cancelPartsTimer = host.after(partsDelay, () => {
                cancelPartsTimer = undefined
                drainParts()
            })
        },

        /** Writes any debounced changes immediately (on blur, attach, background, or leave). */
        flush() {
            if (disposed) return
            if (cancelTextTimer) {
                cancelTextTimer()
                cancelTextTimer = undefined
            }
            if (cancelPartsTimer) {
                cancelPartsTimer()
                cancelPartsTimer = undefined
            }
            drainText()
            drainParts()
        },

        /** Drops pending timers when `send()` is about to own draft persistence. */
        cancelPending() {
            cancelTextTimer?.()
            cancelTextTimer = undefined
            cancelPartsTimer?.()
            cancelPartsTimer = undefined
            textDirty = false
            partsDirty = false
        },

        dispose() {
            if (disposed) return
            disposed = true
            // The host serializes storage for this chat. Enqueue the last edit before a
            // reopened chat can read an earlier write that is still in flight.
            if (textDirty) void host.saveText(textValue).catch(() => {})
            if (partsDirty) void host.saveParts(partsValue).catch(() => {})
            this.cancelPending()
        },
    }
}
