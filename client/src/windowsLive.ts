type Timer = ReturnType<typeof setTimeout>

/** The words inside a text, including the parts that have their own style. */
export function textOf(node: unknown): string {
    if (typeof node === 'string' || typeof node === 'number') return String(node)
    if (Array.isArray(node)) return node.map(textOf).join('')
    const props = (node as { props?: { children?: unknown } } | null | undefined)?.props
    return props ? textOf(props.children) : ''
}

/** What a text says beyond the words that were already spoken. A caption grows while the bot talks. */
export function added(spoken: string, text: string): string {
    if (text === spoken) return ''
    if (!spoken || !text.startsWith(spoken)) return text
    const whole = /^\s/.test(text.slice(spoken.length))
    // The last word may only now be complete.
    return text.slice(whole ? spoken.length : spoken.lastIndexOf(' ') + 1).trim()
}

/**
 * Gathers texts that change together and says them once. Narrator drops an older announcement
 * for a newer one, so text that streams in waits for a pause, but not for longer than `longest`.
 */
export function announcer(say: (text: string) => void, quiet = 300, longest = 3000) {
    const waiting = new Map<object, string>()
    const spoken = new WeakMap<object, string>()
    let pause: Timer | undefined
    let limit: Timer | undefined
    function flush() {
        clearTimeout(pause)
        clearTimeout(limit)
        limit = undefined
        const texts = new Set<string>()
        for (const [owner, text] of waiting) {
            texts.add(added(spoken.get(owner) ?? '', text))
            spoken.set(owner, text)
        }
        texts.delete('')
        waiting.clear()
        if (texts.size) say([...texts].join('\n'))
    }
    return {
        changed(owner: object, text: string) {
            waiting.delete(owner)
            if (text.trim()) waiting.set(owner, text.trim())
            // The same words after a gap are news again.
            else spoken.delete(owner)
            clearTimeout(pause)
            pause = setTimeout(flush, quiet)
            limit ??= setTimeout(flush, longest)
        },
        gone(owner: object) {
            waiting.delete(owner)
        },
    }
}
