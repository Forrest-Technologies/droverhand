// Composer image paste on Android: the host puts a listener on the composer field and reports each
// pasted picture as a one-use ticket in a `composerPaste` event. A session number keeps a composer
// that was replaced from hearing about pictures pasted into its successor.

export type ComposerPasteNative = {
    setPasteSession?: (session: number, tag: number) => void
}

export type ComposerPasteEvents = {
    addListener(name: string, listener: (value: unknown) => void): { remove(): void }
}

export type ComposerPasteHost = {
    native: ComposerPasteNative | undefined
    events: ComposerPasteEvents | undefined
    /** React tag of the composer field, or null before it is mounted. */
    tagOf(field: unknown): number | null | undefined
}

export function createComposerTransfers({ native, events, tagOf }: ComposerPasteHost) {
    let latest = 0
    return function composerTransfers(receive: (ticket?: number, problem?: string) => void, field?: unknown) {
        const tag = field ? tagOf(field) : null
        if (!events || !native?.setPasteSession || !tag) return () => {}
        const session = ++latest
        const sub = events.addListener('composerPaste', (value) => {
            const event = (value ?? {}) as { session?: unknown; ticket?: unknown; problem?: unknown }
            if (event.session !== session) return
            if (typeof event.problem === 'string') receive(undefined, event.problem)
            else if (typeof event.ticket === 'number') receive(event.ticket)
        })
        native.setPasteSession(session, tag)
        return () => {
            sub.remove()
            // A newer composer may already own the session. Only the latest one turns paste off.
            if (session === latest) native.setPasteSession?.(0, tag)
        }
    }
}
