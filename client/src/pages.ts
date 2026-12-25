export type PageKind = 'markdown' | 'board'

export type PageListed = {
    id: string
    title: string
    kind: PageKind
    botId: string
    botName: string
    threadId: string
    version: number
    changedAt: string
}

export type PageFigure = { label: string; value: string; state: string | null }

export type PageBody = {
    kind: PageKind
    title: string
    text?: string | null
    figures?: PageFigure[]
}

export type PageDetail = PageListed & {
    kept: boolean
    body: PageBody
    refreshNote: string | null
    versions: { version: number; changedAt: string }[]
}

export class PageProblem extends Error {}

function record(value: unknown): Record<string, unknown> {
    if (!value || typeof value !== 'object') throw new PageProblem('The server’s page could not be read.')
    return value as Record<string, unknown>
}

function text(value: unknown, what: string): string {
    if (typeof value !== 'string' || !value) throw new PageProblem(`The server’s ${what} could not be read.`)
    return value
}

function listed(value: unknown): PageListed {
    const row = record(value)
    const kind = row.kind
    if (kind !== 'markdown' && kind !== 'board') throw new PageProblem('The server’s page could not be read.')
    return {
        id: text(row.id, 'page'),
        title: text(row.title, 'page'),
        kind,
        botId: text(row.botId, 'page'),
        botName: text(row.botName, 'page'),
        threadId: text(row.threadId, 'page'),
        version: typeof row.version === 'number' ? row.version : 0,
        changedAt: text(row.changedAt, 'page'),
    }
}

export function readPages(value: unknown): PageListed[] {
    if (!Array.isArray(value)) throw new PageProblem('The server’s pages could not be read.')
    return value.map(listed)
}

export function readPage(value: unknown): PageDetail {
    const row = record(value)
    const body = record(row.body)
    const kind = body.kind
    if (kind !== 'markdown' && kind !== 'board') throw new PageProblem('The server’s page could not be read.')
    const figures = Array.isArray(body.figures)
        ? body.figures.map(item => {
            const figure = record(item)
            return {
                label: text(figure.label, 'figure'),
                value: text(figure.value, 'figure'),
                state: typeof figure.state === 'string' ? figure.state : null,
            }
        })
        : undefined
    const versions = Array.isArray(row.versions)
        ? row.versions.map(item => {
            const version = record(item)
            return {
                version: typeof version.version === 'number' ? version.version : 0,
                changedAt: text(version.changedAt, 'version'),
            }
        })
        : []
    return {
        ...listed(row),
        kept: row.kept === true,
        body: {
            kind,
            title: typeof body.title === 'string' ? body.title : listed(row).title,
            text: typeof body.text === 'string' ? body.text : null,
            figures,
        },
        refreshNote: typeof row.refreshNote === 'string' ? row.refreshNote : null,
        versions,
    }
}

export function readAsk(value: unknown): { threadId: string; runId: string } {
    const row = record(value)
    return { threadId: text(row.threadId, 'chat'), runId: text(row.runId, 'run') }
}

export function readPageLink(result: unknown): { id: string; title: string } | undefined {
    let value = result
    if (typeof result === 'string') {
        try { value = JSON.parse(result) } catch { return }
    }
    if (!value || typeof value !== 'object') return
    const row = value as Record<string, unknown>
    if (typeof row.pageId !== 'string' || typeof row.title !== 'string') return
    return { id: row.pageId, title: row.title }
}
