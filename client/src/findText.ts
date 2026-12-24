// The words a conversation draws, in reading order. The same part names mark them on screen,
// so a match found here is the text a person sees.
import type { AgentCard } from './agentCards.ts'
import type { Message } from './client.ts'
import { lookupTitle } from './lookups.ts'
import { drawnBlocks } from './replyBlocks.ts'

export type Segment = { part: string; text: string }

export const textPart = 'text'
export const blockPart = (block: number, row?: number, cell?: number) =>
    'block' + block + (row === undefined ? '' : '/' + row + '/' + cell)
export const filePart = (file: number) => 'file' + file
export const toolPart = (tool: number) => 'tool' + tool
export const lookupPart = (lookup: number, page?: number) =>
    'lookup' + lookup + (page === undefined ? '' : '/' + page)
export const linkPart = (link: number) => 'link' + link
export const cardPart = (card: number, ...place: (string | number)[]) => ['card' + card, ...place].join('/')
export const workPart = (work: number, field: 'task' | 'answer') => 'work' + work + '/' + field

export const isLink = (part: string) => part.startsWith('link')

/** Whether a part belongs to one piece of delegated work, which can be closed. */
export const inWork = (part: string, work: number) => part.startsWith('work' + work + '/')

export function findable(message: Message): Segment[] {
    const found: Segment[] = []
    function add(part: string, text?: string) {
        if (text) found.push({ part, text })
    }
    if (message.text) {
        const blocks = drawnBlocks(message.text, message.blocks, message.role !== 'user')
        if (!blocks.length) add(textPart, message.text)
        blocks.forEach(({ rows, spans }, index) => {
            if (!rows?.length) return add(blockPart(index), wordsOf(spans))
            rows.forEach((cells, row) => cells.forEach((cell, column) =>
                add(blockPart(index, row, column), wordsOf(cell))))
        })
    }
    message.files.forEach((file, index) => add(filePart(index), file.name))
    message.tools.forEach((tool, index) => add(toolPart(index), tool))
    message.lookups?.forEach((item, index) => {
        add(lookupPart(index), lookupTitle(item))
        if (item.kind === 'pages') item.pages.forEach(({ title }, page) => add(lookupPart(index, page), title))
    })
    message.cards?.forEach((card, index) => addCard(card, (place, text) => add(cardPart(index, ...place), text)))
    message.handoffs?.forEach((work, index) => {
        add(workPart(index, 'task'), work.task)
        add(workPart(index, 'answer'), work.answer)
    })
    // A source without a title shows its address, and addresses are not searched.
    message.links?.forEach(({ title, address }, index) => add(linkPart(index), title === address ? '' : title))
    return found
}

const wordsOf = (spans: { text: string }[]) => spans.map(span => span.text).join('')

function addCard({ title, text, content }: AgentCard, add: (place: (string | number)[], text?: string) => void) {
    add(['title'], title)
    if (content.kind === 'fallback') return
    add(['text'], text)
    if (content.kind === 'board') content.figures.forEach(({ label, value }, index) => {
        add(['figure', index, 'label'], label)
        add(['figure', index, 'value'], value)
    })
    const states = content.kind === 'board' ? content.states : content.kind === 'checklist' ? content.items : []
    states.forEach(({ label }, index) => add(['state', index], label))
    if (content.kind === 'board') content.rows.forEach(({ label, value }, index) => {
        add(['row', index, 'label'], label)
        add(['row', index, 'value'], value)
    })
    if (content.kind === 'table') {
        content.columns.forEach((column, index) => add(['column', index], column))
        content.rows.forEach((cells, row) => cells.forEach((cell, index) => add(['cell', row, index], cell)))
    }
    if (content.kind === 'form') content.fields.forEach(({ label }, index) => add(['option', index], label))
    if (content.kind === 'choices' || content.kind === 'replies')
        content.options.forEach((option, index) => add(['option', index], option))
}

/** A refresh makes new message objects. Only one that says something else is read again. */
export function sameWords(a: Message, b: Message) {
    if (a === b) return true
    const names = (message: Message) => message.files.map(file => file.name)
    return a.text === b.text && a.role === b.role && same(a.blocks, b.blocks) && same(names(a), names(b)) &&
        same(a.tools, b.tools) && same(a.cards, b.cards) && same(a.handoffs, b.handoffs) &&
        same(a.lookups, b.lookups) && same(a.links, b.links)
}

const same = (a: unknown, b: unknown) => a === b || JSON.stringify(a) === JSON.stringify(b)
