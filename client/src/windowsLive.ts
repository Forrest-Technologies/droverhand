type Timer = ReturnType<typeof setTimeout>

/** The words inside a text, including the parts that have their own style. */
export function textOf(node: unknown): string {
    if (typeof node === 'string' || typeof node === 'number') return String(node)
    if (Array.isArray(node)) return node.map(textOf).join('')
    const props = (node as { props?: { children?: unknown } } | null | undefined)?.props
    return props ? textOf(props.children) : ''
}

/**
 * Gathers texts that change together and says them once. Narrator drops an older announcement
 * for a newer one, so text that streams in waits for a pause, but not for longer than `longest`.
 */
export function announcer(say: (text: string) => void, quiet = 300, longest = 3000) {
    const waiting = new Map<object, string>()
    let pause: Timer | undefined
    let limit: Timer | undefined
    function flush() {
        clearTimeout(pause)
        clearTimeout(limit)
        limit = undefined
        const texts = [...new Set(waiting.values())]
        waiting.clear()
        if (texts.length) say(texts.join('\n'))
    }
    return {
        changed(owner: object, text: string) {
            waiting.delete(owner)
            if (text.trim()) waiting.set(owner, text.trim())
            clearTimeout(pause)
            pause = setTimeout(flush, quiet)
            limit ??= setTimeout(flush, longest)
        },
        gone(owner: object) {
            waiting.delete(owner)
        },
    }
}
