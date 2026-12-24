// What the memory screens say about notes, what they find among them and what they write to a file.
// Nothing here makes a request, and note text never goes in an address, on the device or in a log.

import type { Memory, Note } from './records.ts'

/** The point where the notes no longer fit a phone screen. It does not limit how many a bot keeps. */
const searchAbove = 12

// A run is given notes when it has one of these. Search by meaning alone does not count.
const noteTools = ['memory.save', 'memory.change', 'memory.forget', 'memory.list']

/** False when every memory tool is off. The server then gives the bot no notes, whether or not they fit. */
export function takesNotes(tools: { name: string; grant: string; ceiling: string }[]): boolean {
    return tools.some(tool => noteTools.includes(tool.name) && tool.grant !== 'off' && tool.ceiling !== 'off')
}

/**
 * Said only when something is left out. `takes` is undefined for a person who may not read the bot's tools,
 * and then the sentence speaks of size alone.
 */
export function fitSentence(bot: string, memory: Memory, takes?: boolean): string {
    const total = memory.notes.length
    const out = memory.notes.filter(note => note.given === false).length
    if (!memory.enabled || !out) return ''
    if (takes === false) return ''
    const rest = out === 1 ? 'The oldest does not fit.' : `The ${count(out)} oldest do not fit.`
    return takes
        ? `${bot} is given ${count(total - out)} of ${count(total)} notes on each run. ${rest}`
        : `${count(total - out)} of ${count(total)} notes fit in what ${bot} can be given on a run. ${rest}`
}

/** Why a bot is given no notes at all, its own or those for every bot. */
export function withheldSentence(bot: string, memory: Memory | undefined, takes?: boolean): string {
    if (memory && !memory.enabled) return `Memory is off for ${bot}, so it is not given these.`
    if (takes === false) return `Every memory tool is off for ${bot}, so it is given no notes.`
    return ''
}

export function searchShows(notes: Note[]): boolean {
    return notes.length > searchAbove
}

/** Every word must appear somewhere in the note. `kept` holds the notes added or changed since the search changed. */
export function filterNotes(notes: Note[], query: string, kept: ReadonlySet<string> = new Set()): Note[] {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean)
    if (!words.length) return notes
    return notes.filter(note => {
        const text = note.text.toLowerCase()
        return kept.has(note.id) || words.every(word => text.includes(word))
    })
}

export function countLine(shown: number, total: number): string {
    return `${count(shown)} of ${count(total)} notes`
}

export function notesFileName(handle: string, now: Date): string {
    const name = handle.replace(/[^\p{L}\p{N}]/gu, '') || 'bot'
    const day = [now.getFullYear(), now.getMonth() + 1, now.getDate()].map(part => String(part).padStart(2, '0'))
    return `${name}-notes-${day.join('-')}.md`
}

/** Always every note. The text came from a bot or a person, so it stays the text of a list item. */
export function notesFile({ bot, person, notes, now }: {
    bot: string
    person: string
    notes: Note[]
    now: Date
}): string {
    const lines = notes.map(note => {
        const by = note.writtenBy === 'bot' ? plain(oneLine(bot)) : 'you'
        const text = note.text.split(/\r\n|[\n\r\u000b\u000c\u0085\u2028\u2029]/).map(plain)
        const [first = '', ...rest] = text.filter(Boolean)
        return ['- ' + first, ...rest.map(line => '  ' + line),
            `  Written by ${by}, ${new Date(note.changedAt).toLocaleDateString()}`].join('\n')
    })
    return [
        `# What ${plain(oneLine(bot))} remembers about ${plain(oneLine(person))}`,
        `Saved ${now.toLocaleString()}. ${count(notes.length)} ${notes.length === 1 ? 'note' : 'notes'}.`,
        lines.join('\n\n'),
    ].join('\n\n') + '\n'
}

function oneLine(text: string): string {
    return text.replace(/\s+/g, ' ')
}

// Keeps one line from reading as Markdown: no heading, list, table, picture, link or address that opens.
function plain(line: string): string {
    return line.trim()
        .replace(/[\\`*_[\]<>|~&]/g, '\\$&')
        .replace(/:\/\//g, ':\\/\\/')
        .replace(/\bwww\./gi, match => match.slice(0, -1) + '\\.')
        .replace(/(\S)@(?=\S)/g, '$1\\@')
        .replace(/^([#+=-])/, '\\$1')
        .replace(/^(\d+)([.)])/, '$1\\$2')
}

function count(value: number): string {
    return value.toLocaleString()
}
