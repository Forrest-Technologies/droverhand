// Native notice files can exceed a megabyte. Keep each selectable text view
// small enough to lay out independently and break at a line where possible.
export function noticeBlocks(text: string) {
    const limit = 4096
    const blocks: string[] = []
    let start = 0
    while (text.length - start > limit) {
        let end = text.lastIndexOf('\n', start + limit - 1) + 1
        if (end <= start) {
            end = start + limit
            if (text.charCodeAt(end - 1) >= 0xd800 && text.charCodeAt(end - 1) <= 0xdbff) end--
        }
        blocks.push(text.slice(start, end))
        start = end
    }
    blocks.push(text.slice(start))
    return blocks
}
