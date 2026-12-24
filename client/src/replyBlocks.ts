import { lexer, type MarkedToken, type Token, type Tokens } from 'marked'
import type { ReplyBlock, Span } from './Reply'

const plain = { strong: false, emphasis: false, struck: false, machine: false }

// A knowledge page: its address in this space, or its file counted from the top of its base.
const pageLink = /^\/knowledge\/|^(?!\/)[^:#]+\.md(#|$)/i

// Only produce native text. Never evaluate HTML or fetch a model-supplied image.
function inline(tokens: Token[], style = plain): Span[] {
    return (tokens as MarkedToken[]).flatMap((token): Span[] => {
        switch (token.type) {
            case 'strong':
                return inline(token.tokens, { ...style, strong: true })
            case 'em':
                return inline(token.tokens, { ...style, emphasis: true })
            case 'del':
                return inline(token.tokens, { ...style, struck: true })
            case 'codespan':
                return [{ text: token.text, style: { ...style, machine: true } }]
            case 'br':
                return [{ text: '\n', style }]
            case 'link': {
                const label = inline(token.tokens, style)
                if (token.href !== token.text && /^(https?:\/\/|mailto:)/i.test(token.href)) {
                    label.push({ text: ' (' + token.href + ')', style })
                }
                return pageLink.test(token.href) ? label.map(span => ({ ...span, page: token.href })) : label
            }
            case 'image':
                return [{ text: token.text || token.raw, style }]
            case 'text':
                if (token.tokens) return inline(token.tokens, style)
                return [{ text: token.text, style }]
            case 'escape':
                return [{ text: token.text, style }]
            default:
                return [{ text: token.raw, style }]
        }
    })
}

function row(cells: Tokens.TableCell[]) {
    return cells.map(cell => inline(cell.tokens))
}

export function replyBlocks(text: string): ReplyBlock[] {
    const blocks: ReplyBlock[] = []
    function append(tokens: Token[], depth = 0, quoted = false) {
        for (const token of tokens as MarkedToken[]) {
            const block: ReplyBlock = { kind: token.type, spans: [], depth, quoted }
            switch (token.type) {
                case 'space':
                case 'def':
                case 'checkbox':
                    continue
                case 'blockquote':
                    append(token.tokens, depth, true)
                    continue
                case 'list':
                    token.items.forEach((item: Tokens.ListItem, index: number) => {
                        const start = blocks.length
                        append(item.tokens, depth + 1, quoted)
                        if (blocks[start]) {
                            blocks[start].marker = item.task ? (item.checked ? '☑' : '☐')
                                : token.ordered ? Number(token.start) + index + '.' : '•'
                        }
                    })
                    continue
                case 'table':
                    block.rows = [row(token.header), ...token.rows.map(row)]
                    break
                case 'code':
                    block.kind = 'pre'
                    block.language = token.lang
                    block.spans = [{ text: token.text, style: plain }]
                    break
                case 'heading':
                    block.kind = 'h' + token.depth
                    block.spans = inline(token.tokens)
                    break
                case 'hr':
                    break
                default:
                    block.spans = inline("tokens" in token && token.tokens ? token.tokens : [token])
            }
            blocks.push(block)
        }
    }
    try {
        append(lexer(text))
        return blocks
    } catch {
        // A parser failure (for example, excessive nesting) must leave the reply readable.
        return []
    }
}

/** The blocks a message is drawn from. Without any, its text is drawn as it is. */
export function drawnBlocks(text: string, supplied: ReplyBlock[] | undefined, format: boolean): ReplyBlock[] {
    return supplied?.length ? supplied : format ? replyBlocks(text) : []
}
