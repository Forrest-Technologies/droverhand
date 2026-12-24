// What a bot keeps about a subject: the pages of a base, their history, their links and an import.
// Titles, paths and texts come from people, bots and files. They are drawn as text and never followed.

export type BaseBot = { botId: string; canWrite: boolean }
export type KnowledgeBase = {
    id: string
    /** A shared base has a name. A bot's own base has the bot instead. */
    name: string | null
    botId: string | null
    bots: BaseBot[]
    pages: number
    unchecked: number
    updatedAt: string
}
export type KnowledgeBases = {
    bases: KnowledgeBase[]
    pages: number
    maxPages: number | null
    maxPageCharacters: number | null
}
export type PageListed = { id: string; path: string; title: string; tainted: boolean; updatedAt: string }
export type PageSource = {
    threadId: string | null
    messageId: string | null
    fileId: string | null
    fileName: string | null
}
export type PageLink = { path: string; id: string | null; title: string | null }
export type KnowledgePage = PageListed & {
    baseId: string
    text: string
    source: PageSource | null
    links: PageLink[]
    linkedFrom: { id: string; path: string; title: string }[]
    createdAt: string
}
/** The page after a write, and what Undo takes. A null change means that nothing changed. */
export type ChangedPage = { page: KnowledgePage | null; changeId: string | null }
export const changeKinds = [
    'created', 'changed', 'relinked', 'merged', 'removed', 'approved', 'imported', 'undone',
] as const
export type ChangeKind = typeof changeKinds[number]
export type PageChange = {
    id: string
    number: number
    pageId: string
    operationId: string
    kind: ChangeKind
    path: string
    title: string
    userId: string | null
    botId: string | null
    threadId: string | null
    at: string
    /** The person who is signed in made this change. */
    mine: boolean
}
export type PageHistory = { changes: PageChange[]; older: number | null }
export type PageVersion = { path: string; title: string; text: string; tainted: boolean }
export type PageChangeDetail = { change: PageChange; before: PageVersion | null; after: PageVersion | null }
export type PageFound = {
    id: string
    path: string
    title: string
    tainted: boolean
    snippet: string
    matches: { start: number; length: number }[]
}
export type GraphLink = { from: string; to: string | null; path: string }
export type KnowledgeGraph = { pages: PageListed[]; links: GraphLink[] }
export type ReviewedPage = {
    path: string
    title: string
    text: string
    cut: boolean
    change: 'new' | 'replaces' | 'same'
    problem: string | null
}
export type ImportReview = { reviewed: string; pages: ReviewedPage[]; otherFiles: number; problem: string | null }
export type ImportKept = { created: number; replaced: number; leftOut: number; changeId: string | null }
export type SearchIndex = { state: string; sentence: string }
/** Kept on the device. A folder is named by a page in it and its depth, so no path is stored. */
export type KnowledgeView = { base?: string; asList?: boolean; open?: [page: string, depth: number][] }

type Named = { id: string; name: string }

export const removedBotPages = 'Pages of a removed bot'
export const pageLimits = { title: 200, path: 200, name: 100 } as const
export const drawnAtOnce = 300
/** A search is sent this long after the last key. */
export const searchPause = 300

const order = new Intl.Collator(undefined, { sensitivity: 'base', numeric: true })
const byWord = (left: string, right: string) => order.compare(left, right) || (left < right ? -1 : left > right ? 1 : 0)

export function counted(count: number, one: string, many = one + 's') {
    return `${count.toLocaleString()} ${count === 1 ? one : many}`
}

export function baseName(base: KnowledgeBase, bots: Named[]) {
    return base.name ?? bots.find(bot => bot.id === base.botId)?.name ?? removedBotPages
}

/** One line of the base choice. A bot that has written nothing has no base yet. */
export type BaseChoice = { id: string; name: string; base?: KnowledgeBase; bot?: string }

/** Shared bases first, then the bots, each by the alphabet. The pages of a removed bot come last. */
export function baseChoices(bases: KnowledgeBase[], bots: Named[]): BaseChoice[] {
    const known = new Set(bots.map(bot => bot.id))
    const named = (rows: BaseChoice[]) => rows.sort((left, right) => byWord(left.name, right.name))
    const own = new Map(bases.flatMap(base => base.botId ? [[base.botId, base] as const] : []))
    return [
        ...named(bases.filter(base => !base.botId).map(base => ({ id: base.id, name: base.name ?? '', base }))),
        ...named(bots.map(bot => {
            const base = own.get(bot.id)
            return { id: base?.id ?? bot.id, name: bot.name, base, bot: bot.id }
        })),
        ...bases.filter(base => base.botId && !known.has(base.botId))
            .map(base => ({ id: base.id, name: removedBotPages, base })),
    ]
}

export type TreeRow =
    | { kind: 'folder'; key: string; path: string; name: string; level: number; open: boolean; pages: number }
    | { kind: 'page'; key: string; page: PageListed; level: number; showPath: boolean }

type Folder = { folders: Map<string, Folder>; pages: PageListed[]; count: number }

function foldersOf(pages: PageListed[]) {
    const top: Folder = { folders: new Map(), pages: [], count: 0 }
    for (const page of pages) {
        let at = top
        at.count++
        for (const name of page.path.split('/').slice(0, -1)) {
            let next = at.folders.get(name)
            if (!next) at.folders.set(name, next = { folders: new Map(), pages: [], count: 0 })
            at = next
            at.count++
        }
        at.pages.push(page)
    }
    return top
}

/** The rows of the tree as they are drawn. Without `open` every folder is open. */
export function treeRows(pages: PageListed[], open?: ReadonlySet<string>): TreeRow[] {
    const rows: TreeRow[] = []
    function add(folder: Folder, above: string, level: number) {
        const titles = new Map<string, number>()
        for (const { title } of folder.pages) titles.set(title, (titles.get(title) ?? 0) + 1)
        const row = (page: PageListed): TreeRow =>
            ({ kind: 'page', key: page.id, page, level, showPath: titles.get(page.title)! > 1 })
        const sorted = [...folder.pages].sort((left, right) => byWord(left.title, right.title) || byWord(left.path, right.path))
        const index = above ? undefined : sorted.find(page => page.path === 'index')
        if (index) rows.push(row(index))
        for (const name of [...folder.folders.keys()].sort(byWord)) {
            const child = folder.folders.get(name)!
            const path = above + name
            const shown = !open || open.has(path)
            rows.push({ kind: 'folder', key: 'folder/' + path, path, name, level, open: shown, pages: child.count })
            if (shown) add(child, path + '/', level + 1)
        }
        for (const page of sorted) if (page !== index) rows.push(row(page))
    }
    add(foldersOf(pages), '', 1)
    return rows
}

export function foldersAbove(path: string) {
    const names = path.split('/').slice(0, -1)
    return names.map((_, depth) => names.slice(0, depth + 1).join('/'))
}

export function keptFolders(open: ReadonlySet<string>, pages: PageListed[]): NonNullable<KnowledgeView['open']> {
    return [...open].flatMap(folder => {
        const inside = pages.find(page => page.path.startsWith(folder + '/'))
        return inside ? [[inside.id, folder.split('/').length] as [string, number]] : []
    })
}

export function openFolders(kept: KnowledgeView['open'], pages: PageListed[]) {
    const paths = new Map(pages.map(page => [page.id, page.path]))
    return new Set((kept ?? []).flatMap(([id, depth]) => foldersAbove(paths.get(id) ?? '')[depth - 1] ?? []))
}

export type TreeStep = { to: number } | { open: string } | { close: string } | { choose: string }

/** What one key does in the tree. `at` is the row that has the focus. */
export function treeStep(rows: TreeRow[], at: number, key: string): TreeStep | undefined {
    const row = rows[at]
    if (!row) return
    const last = rows.length - 1
    if (key === 'ArrowDown') return { to: Math.min(last, at + 1) }
    if (key === 'ArrowUp') return { to: Math.max(0, at - 1) }
    if (key === 'Home') return { to: 0 }
    if (key === 'End') return { to: last }
    if (key === 'ArrowRight') {
        if (row.kind !== 'folder') return
        return row.open ? { to: Math.min(last, at + 1) } : { open: row.path }
    }
    if (key === 'ArrowLeft') {
        if (row.kind === 'folder' && row.open) return { close: row.path }
        for (let above = at - 1; above >= 0; above--) {
            if (rows[above].level < row.level) return { to: above }
        }
        return
    }
    if (key === 'Enter' || key === ' ') {
        if (row.kind === 'page') return { choose: row.page.id }
        return row.open ? { close: row.path } : { open: row.path }
    }
    if ([...key].length !== 1) return
    const letter = key.toLocaleLowerCase()
    for (let step = 1; step <= rows.length; step++) {
        const next = (at + step) % rows.length
        const name = rows[next].kind === 'page' ? rows[next].page.title : rows[next].name
        if (name.toLocaleLowerCase().startsWith(letter)) return { to: next }
    }
}

/** The page a link inside a page names, counted from the top of the base. Undefined for any other link. */
export function pageTarget(href: string) {
    const file = href.split('#', 1)[0]
    if (!/\.md$/i.test(file) || file.includes(':') || file.startsWith('/')) return
    try {
        return decodeURIComponent(file).replace(/\.md$/i, '')
    } catch {
        return
    }
}

export function linkTo(page: { path: string; title: string }) {
    return `[${page.title.replace(/[\\[\]`]/g, '\\$&')}](${page.path}.md)`
}

/** The text without a first heading that only says the title again. */
export function pageBody(page: { title: string; text: string }) {
    const heading = /^\s*#[ \t]+([^\n]+?)[ \t]*#*[ \t]*(?:\n+|$)/.exec(page.text)
    return heading?.[1] === page.title ? page.text.slice(heading[0].length) : page.text
}

/** Which field a refused save is about, so its sentence can stand there. */
export function refusedField(sentence: string): 'path' | 'title' | 'text' | undefined {
    if (/\bpath\b/.test(sentence)) return 'path'
    if (/\btitle\b/.test(sentence)) return 'title'
    if (/ characters, and this one has /.test(sentence)) return 'text'
}

export const pageChanged = 'This page has changed since you opened it.'
export const knowledgeGone = 'This page or knowledge base is no longer here.'

export function changedBy(change: PageChange, bots: Named[]) {
    if (change.botId) return bots.find(bot => bot.id === change.botId)?.name ?? 'A removed bot'
    if (change.mine) return 'You'
    return change.userId ? 'Another person' : 'Someone who is no longer here'
}

const sentences: Record<ChangeKind, (name: string, title: string) => string> = {
    created: (name, title) => `${name} created ${title}`,
    changed: (name, title) => `${name} changed ${title}`,
    relinked: (name, title) => `${name} moved a page that ${title} links to`,
    merged: (name, title) => `${name} merged ${title} into another page`,
    removed: (name, title) => `${name} removed ${title}`,
    approved: (name, title) => `${name} approved ${title}`,
    imported: (name, title) => `${name} imported ${title}`,
    undone: (name, title) => `${name} undid a change to ${title}`,
}

export type HistoryRow = { key: string; sentence: string; lines: PageChange[] }

/** Lines of one operation, such as a merge and the links it moved, are one row. */
export function historyRows(changes: PageChange[], bots: Named[]): HistoryRow[] {
    const groups: PageChange[][] = []
    for (const change of changes) {
        const last = groups.at(-1)
        if (last?.[0].operationId === change.operationId) last.push(change)
        else groups.push([change])
    }
    return groups.map(lines => {
        // The newest line is first. The line that began the operation names the row.
        const first = lines.at(-1)!
        const more = lines.length - 1
        return {
            key: first.id,
            lines,
            sentence: sentences[first.kind](changedBy(first, bots), first.title) +
                (more ? ` and ${first.kind === 'merged' ? 'changed ' : ''}${counted(more, 'more page')}` : ''),
        }
    })
}

/** Whether a page of the row was changed again by something else, so that an undo leaves it as it is. */
export function changedSince(row: HistoryRow, changes: PageChange[]) {
    const undone = row.lines.at(-1)!
    return row.lines.some(line => line.pageId !== undone.pageId && changes.some(change =>
        change.pageId === line.pageId && change.number > line.number && change.operationId !== line.operationId))
}

export type TextPart = { kind: 'same' | 'before' | 'after'; text: string }

const versionLines = (page: PageVersion) => [page.title, page.path, '', ...page.text.split('\n')]
// Two long texts with nothing in common are one change. Comparing every line would hold up the screen.
const comparedLines = 1_000_000

/** One page before and after a change, as groups of lines. */
export function comparedPages(before: PageVersion, after: PageVersion): TextPart[] {
    const old = versionLines(before), now = versionLines(after)
    let start = 0, end = 0
    while (start < Math.min(old.length, now.length) && old[start] === now[start]) start++
    while (end < Math.min(old.length, now.length) - start && old.at(-1 - end) === now.at(-1 - end)) end++
    const left = old.slice(start, old.length - end), right = now.slice(start, now.length - end)
    const lines: { kind: TextPart['kind']; line: string }[] = old.slice(0, start).map(line => ({ kind: 'same', line }))
    const push = (kind: TextPart['kind'], line: string) => lines.push({ kind, line })
    let i = 0, j = 0
    if (left.length * right.length <= comparedLines) {
        const width = right.length + 1
        const common = new Uint32Array((left.length + 1) * width)
        for (let a = left.length - 1; a >= 0; a--) {
            for (let b = right.length - 1; b >= 0; b--) {
                common[a * width + b] = left[a] === right[b] ? common[(a + 1) * width + b + 1] + 1
                    : Math.max(common[(a + 1) * width + b], common[a * width + b + 1])
            }
        }
        while (i < left.length && j < right.length) {
            if (left[i] === right[j]) push('same', (j++, left[i++]))
            else if (common[(i + 1) * width + j] >= common[i * width + j + 1]) push('before', left[i++])
            else push('after', right[j++])
        }
    }
    while (i < left.length) push('before', left[i++])
    while (j < right.length) push('after', right[j++])
    for (const line of old.slice(old.length - end)) push('same', line)
    const parts: TextPart[] = []
    for (let from = 0, to = 0; from < lines.length; from = to) {
        const same = lines[from].kind === 'same'
        while (to < lines.length && (lines[to].kind === 'same') === same) to++
        // Within one change, the old lines stand together above the new ones.
        for (const kind of same ? ['same'] as const : ['before', 'after'] as const) {
            const found = lines.slice(from, to).filter(item => item.kind === kind)
            if (found.length) parts.push({ kind, text: found.map(item => item.line).join('\n') })
        }
    }
    return parts
}

/** The words of a found text, with the ones that matched marked. */
export function markedWords({ snippet, matches }: Pick<PageFound, 'snippet' | 'matches'>) {
    const parts: { text: string; found: boolean }[] = []
    let from = 0
    for (const { start, length } of [...matches].sort((left, right) => left.start - right.start)) {
        if (start < from || start + length > snippet.length) continue
        if (start > from) parts.push({ text: snippet.slice(from, start), found: false })
        parts.push({ text: snippet.slice(start, start + length), found: true })
        from = start + length
    }
    if (from < snippet.length) parts.push({ text: snippet.slice(from), found: false })
    return parts
}

export function importCounts(review: ImportReview, replace: boolean) {
    const count = (change: ReviewedPage['change']) =>
        review.pages.filter(page => !page.problem && page.change === change).length
    const replaces = count('replaces'), fresh = count('new')
    return {
        replaces,
        kept: fresh + (replace ? replaces : 0),
        nothing: !!review.pages.length && !fresh && !replaces && review.pages.every(page => !page.problem),
    }
}

export function importedSentence({ created, replaced }: ImportKept) {
    const pages = created + replaced
    if (pages === 1) return 'Imported 1 page. It is marked as not checked.'
    return `Imported ${counted(pages, 'page')}. They are marked as not checked.`
}

/** The name of the saved archive: the base's own, without what a file name cannot hold. */
export function archiveName(name: string) {
    const safe = name.replace(/[\\/:*?"<>|\p{Cc}\s]+/gu, ' ').replace(/^[\s.]+/, '').trim().slice(0, 100)
    return (safe || 'knowledge') + '.zip'
}
