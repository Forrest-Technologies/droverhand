import { lexer, type MarkedToken, type Token, type Tokens } from 'marked'
import type { ReplyBlock, Span } from './Reply'
import { fenceLanguage, layOutJson } from './syntax.ts'

const plain = { strong: false, emphasis: false, struck: false, machine: false }

// A knowledge page: its address in this space, or its file counted from the top of its base.
const pageLink = /^\/knowledge\/|^(?!\/)[^:#]+\.md(#|$)/i

// A finished JSON block is laid out one value per line. A block still streaming in stays as written,
// so it does not jump between layouts while it arrives.
const closedFence = /\n[ ]{0,3}(`{3,}|~{3,})[ \t]*\n?$/
function laidOut(code: string, raw: string, language?: string) {
    if (fenceLanguage(language)?.toLowerCase() !== 'json' || code.length > 200_000 || !closedFence.test(raw)) return code
    return layOutJson(code)
}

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

const blockCache = new Map<string, ReplyBlock[]>()
const blockCacheLimit = 128

function cachedBlocks(text: string): ReplyBlock[] {
    const hit = blockCache.get(text)
    if (hit) {
        blockCache.delete(text)
        blockCache.set(text, hit)
        return hit
    }
    const parsed = parseBlocks(text)
    if (blockCache.size >= blockCacheLimit) blockCache.delete(blockCache.keys().next().value!)
    blockCache.set(text, parsed)
    return parsed
}

function parseBlocks(text: string): ReplyBlock[] {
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
                    block.spans = [{ text: laidOut(token.text, token.raw, token.lang), style: plain }]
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

export function replyBlocks(text: string): ReplyBlock[] {
    if (!text) return []
    return cachedBlocks(text)
}

export type StreamBlockCache = {
    prefix: string
    prefixBlocks: ReplyBlock[]
}

const referenceDef = /^[ ]{0,3}\[[^\]]+\]:/m
const fenceLine = /^[ ]{0,3}(`{3,}|~{3,})/
const specialContinuation = /^[ \t]|^(?:>|[-+*]\s|\d+[.)]\s|\||={2,}|-{2,})/
const listLine = /^[ ]{0,3}(?:[-+*]\s|\d+[.)]\s)/

/**
 * Finds the last safe paragraph boundary (`\n\n`) outside code fences and lists/tables/quotes
 * where the prefix can be lexed independently without changing the resulting AST.
 */
function safeSplitIndex(text: string): number {
    if (text.length < 256 || referenceDef.test(text)) return -1
    let fence: { char: string; len: number } | undefined
    let split = -1
    let lineStart = 0
    let prevBlank = false
    let prevWasList = false
    for (let i = 0; i <= text.length; i++) {
        if (i < text.length && text[i] !== '\n') continue
        const line = text.slice(lineStart, i).replace(/\r$/, '')
        const blank = line.trim().length === 0
        if (fence) {
            const close = line.match(fenceLine)
            if (close && close[1][0] === fence.char && close[1].length >= fence.len && line.slice(close[0].length).trim() === '') {
                fence = undefined
            }
        } else {
            const open = line.match(fenceLine)
            if (open) {
                fence = { char: open[1][0], len: open[1].length }
                prevWasList = false
            } else if (blank && !prevBlank && lineStart > 0 && i < text.length) {
                const rest = text.slice(i + 1)
                if (rest.length > 0 && !prevWasList && !specialContinuation.test(rest)) {
                    split = i + 1
                }
            } else if (!blank) {
                prevWasList = listLine.test(line)
            }
        }
        prevBlank = blank
        lineStart = i + 1
    }
    return fence ? -1 : split
}

/**
 * Incremental parser for streaming replies: caches parsed blocks for completed paragraphs and
 * only re-lexes the active tail block. Falls back to full parse whenever structure could span blocks.
 */
export function streamingReplyBlocks(text: string, cache: StreamBlockCache): ReplyBlock[] {
    if (!text) {
        cache.prefix = ''
        cache.prefixBlocks = []
        return []
    }
    const split = safeSplitIndex(text)
    if (split <= 0) {
        cache.prefix = ''
        cache.prefixBlocks = []
        return parseBlocks(text)
    }
    const prefix = text.slice(0, split)
    const tail = text.slice(split)
    if (prefix !== cache.prefix) {
        if (cache.prefix && prefix.startsWith(cache.prefix)) {
            const delta = prefix.slice(cache.prefix.length)
            cache.prefix = prefix
            cache.prefixBlocks = [...cache.prefixBlocks, ...parseBlocks(delta)]
        } else {
            cache.prefix = prefix
            cache.prefixBlocks = parseBlocks(prefix)
        }
    }
    const tailBlocks = tail ? parseBlocks(tail) : []
    return tailBlocks.length ? [...cache.prefixBlocks, ...tailBlocks] : cache.prefixBlocks
}

/** The blocks a message is drawn from. Without any, its text is drawn as it is. */
export function drawnBlocks(text: string, supplied: ReplyBlock[] | undefined, format: boolean): ReplyBlock[] {
    return supplied?.length ? supplied : format ? replyBlocks(text) : []
}

// Adjacent paragraphs can share one native selection. Keep each original block
// index for Find and leave structural elements and interactive links independent.
export function groupParagraphs(blocks: ReplyBlock[]) {
    const groups: { index: number; paragraphs: ReplyBlock[] }[] = []
    let previous = false
    blocks.forEach((block, index) => {
        const prose = block.kind === 'paragraph' && !block.quoted && !block.depth && !block.marker &&
            !block.rows && !block.spans.some(span => span.page)
        if (prose && previous) groups[groups.length - 1].paragraphs.push(block)
        else groups.push({ index, paragraphs: [block] })
        previous = prose
    })
    return groups
}
