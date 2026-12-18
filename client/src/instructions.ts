export type Block = { id: string | null; name: string; text: string; enabled: boolean }
export type Rules = { defaultStyle: string; blocks: Block[] }
export function moveBlock(list: Block[], index: number, step: -1 | 1) {
    const target = index + step
    if (!list[index] || !list[target]) return list
    const next = list.slice()
    next[index] = list[target]
    next[target] = list[index]
    return next
}
export function changes(original: Rules, edited: Rules) {
    const edits: Partial<Rules> = {}
    if (original.defaultStyle !== edited.defaultStyle) edits.defaultStyle = edited.defaultStyle
    if (
        original.blocks.length !== edited.blocks.length ||
        original.blocks.some((entry, i) => {
            const value = edited.blocks[i]
            return (
                entry.id !== value.id ||
                entry.name !== value.name ||
                entry.text !== value.text ||
                entry.enabled !== value.enabled
            )
        })
    )
        edits.blocks = edited.blocks
    return edits
}
