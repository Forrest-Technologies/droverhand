// GTK counts Unicode code points. JavaScript strings and message references count UTF-16 units.
export function gtkSelection(text: string, range: { start: number; end: number }) {
    let start = range.start
    let end = range.end
    let index = 0
    for (const character of text) {
        if (index >= range.end) break
        if (character.length === 2) {
            if (index < range.start) start++
            end++
        }
        index++
    }
    return { start, end }
}

export function gtkCaret(text: string, offset: number) {
    let index = 0
    for (const character of text) {
        if (offset <= 0) break
        offset -= character.length
        index++
    }
    return index
}
