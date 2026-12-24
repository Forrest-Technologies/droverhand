// The places of the pages in the drawing of their links. They are worked out once, before the first
// drawing, and the same base always gives the same drawing.

import { counted, treeRows, type GraphLink, type KnowledgeGraph, type PageListed } from './knowledge.ts'

/** A page, or a path that a page links to and where no page is. */
export type Dot = { key: string; title: string; page?: PageListed; path: string }
export type Line = { from: string; to: string }
export type Drawing = { dots: Dot[]; lines: Line[] }
export type Place = { x: number; y: number }

const missing = (path: string) => 'missing/' + path

/** The dots in the order of the tree, then the paths with no page. */
export function drawingOf(graph: KnowledgeGraph): Drawing {
    const dots: Dot[] = treeRows(graph.pages).flatMap(row => row.kind === 'page'
        ? [{ key: row.page.id, title: row.page.title, page: row.page, path: row.page.path }] : [])
    const known = new Set(dots.map(dot => dot.key))
    const lines = graph.links.filter(link => known.has(link.from) && (link.to === null || known.has(link.to)))
        .map(link => ({ from: link.from, to: link.to ?? missing(link.path) }))
    for (const link of graph.links) {
        const key = missing(link.path)
        if (link.to !== null || !known.has(link.from) || known.has(key)) continue
        known.add(key)
        dots.push({ key, title: link.path, path: link.path })
    }
    return { dots, lines }
}

/** The pages that are at most two links away from one page, in either direction. */
export function nearPages(graph: KnowledgeGraph, page: string, steps = 2): KnowledgeGraph {
    let reached = new Set([page]), edge = reached
    for (let step = 0; step < steps; step++) {
        const next = new Set<string>()
        for (const { from, to } of graph.links) {
            if (to && edge.has(from) && !reached.has(to)) next.add(to)
            if (to && edge.has(to) && !reached.has(from)) next.add(from)
        }
        reached = new Set([...reached, ...next])
        edge = next
    }
    return {
        pages: graph.pages.filter(item => reached.has(item.id)),
        links: graph.links.filter(link => reached.has(link.from) && (!link.to || reached.has(link.to))),
    }
}

export type PageLinks = { page: PageListed; to: GraphLink[]; from: PageListed[] }

/** The same links in words: every page with the pages it links to and the ones that link to it. */
export function linkedPages(graph: KnowledgeGraph): PageLinks[] {
    const pages = new Map(graph.pages.map(page => [page.id, page]))
    return treeRows(graph.pages).flatMap(row => row.kind === 'page' ? [{
        page: row.page,
        to: graph.links.filter(link => link.from === row.page.id),
        from: graph.links.flatMap(link => link.to === row.page.id && pages.has(link.from) ? [pages.get(link.from)!] : []),
    }] : [])
}

export function dotName(dot: Dot, lines: Line[]) {
    if (!dot.page) return dot.title + ', no page yet'
    const to = lines.filter(line => line.from === dot.key).length
    const from = lines.filter(line => line.to === dot.key).length
    return `${dot.title}, links to ${counted(to, 'page')}, linked from ${counted(from, 'page')}`
}

const spiral = Math.PI * (3 - Math.sqrt(5))
const reach = 3

/** Linked pages pull together and all pages push apart. The unit is the length of one link. */
export function places({ dots, lines }: Drawing): Map<string, Place> {
    const index = new Map(dots.map((dot, at) => [dot.key, at]))
    const beside: number[][] = dots.map(() => [])
    const pairs = lines.flatMap(({ from, to }) => {
        const a = index.get(from)!, b = index.get(to)!
        if (a === b) return []
        beside[a].push(b)
        beside[b].push(a)
        return [[a, b]]
    })
    // Pages that belong together start together, so few lines cross.
    const first: number[] = [], seen = new Set<number>()
    const wide = dots.map((_, at) => at).sort((a, b) => beside[b].length - beside[a].length || a - b)
    for (const at of wide) {
        const queue = seen.has(at) ? [] : [at]
        seen.add(at)
        for (const next of queue) {
            first.push(next)
            for (const other of beside[next]) if (!seen.has(other)) {
                seen.add(other)
                queue.push(other)
            }
        }
    }
    const x = new Float64Array(dots.length), y = new Float64Array(dots.length)
    first.forEach((at, step) => {
        const far = 0.8 * Math.sqrt(step)
        x[at] = far * Math.cos(step * spiral)
        y[at] = far * Math.sin(step * spiral)
    })
    const rounds = dots.length > 600 ? 80 : 240
    for (let round = 0; round < rounds; round++) {
        const dx = new Float64Array(dots.length), dy = new Float64Array(dots.length)
        const cells = new Map<string, number[]>()
        const cell = (at: number) => [Math.floor(x[at] / reach), Math.floor(y[at] / reach)]
        dots.forEach((_, at) => {
            const key = cell(at).join()
            const group = cells.get(key)
            if (group) group.push(at)
            else cells.set(key, [at])
        })
        dots.forEach((_, at) => {
            const [column, row] = cell(at)
            for (let i = column - 1; i <= column + 1; i++) for (let j = row - 1; j <= row + 1; j++) {
                for (const other of cells.get(i + ',' + j) ?? []) {
                    if (other === at) continue
                    const awayX = x[at] - x[other], awayY = y[at] - y[other]
                    const far = Math.max(0.05, Math.hypot(awayX, awayY))
                    if (far > reach) continue
                    const push = 1 / (far * far)
                    dx[at] += awayX * push
                    dy[at] += awayY * push
                }
            }
            // A page with no link still belongs to the drawing.
            dx[at] -= x[at] * 0.08
            dy[at] -= y[at] * 0.08
        })
        for (const [a, b] of pairs) {
            const alongX = x[b] - x[a], alongY = y[b] - y[a]
            const pull = Math.hypot(alongX, alongY)
            dx[a] += alongX * pull
            dy[a] += alongY * pull
            dx[b] -= alongX * pull
            dy[b] -= alongY * pull
        }
        const most = 0.6 * (1 - round / rounds) + 0.01
        dots.forEach((_, at) => {
            const far = Math.hypot(dx[at], dy[at])
            if (!far) return
            const step = Math.min(most, far * 0.2) / far
            x[at] += dx[at] * step
            y[at] += dy[at] * step
        })
    }
    return new Map(dots.map((dot, at) => [dot.key, { x: x[at], y: y[at] }]))
}

export type View = { scale: number; x: number; y: number }

/** The size and position that shows every dot. A small drawing is not blown up. */
export function fit(found: Iterable<Place>, width: number, height: number, edge: number, largest: number): View {
    const all = [...found]
    if (!all.length || width <= 0 || height <= 0) return { scale: largest, x: width / 2, y: height / 2 }
    const left = Math.min(...all.map(place => place.x)), right = Math.max(...all.map(place => place.x))
    const top = Math.min(...all.map(place => place.y)), bottom = Math.max(...all.map(place => place.y))
    const scale = Math.min(largest,
        Math.max(1, width - 2 * edge) / Math.max(right - left, 0.01),
        Math.max(1, height - 2 * edge) / Math.max(bottom - top, 0.01))
    return { scale, x: width / 2 - scale * (left + right) / 2, y: height / 2 - scale * (top + bottom) / 2 }
}

/** The view after a change of size that keeps the point under the fingers where it is. */
export function zoomed(view: View, factor: number, at: Place, smallest: number, largest: number): View {
    const scale = Math.min(largest, Math.max(smallest, view.scale * factor))
    const change = scale / view.scale
    return { scale, x: at.x - (at.x - view.x) * change, y: at.y - (at.y - view.y) * change }
}

export type Label = { key: string; x: number; y: number; width: number }

/** The titles that fit without covering each other, the first ones first. */
export function roomForTitles(labels: Label[], height: number, always: ReadonlySet<string>) {
    const taken: Label[] = []
    const shown = new Set<string>()
    for (const label of [...labels].sort((a, b) => Number(always.has(b.key)) - Number(always.has(a.key)))) {
        const covers = taken.some(other => Math.abs(other.y - label.y) < height &&
            Math.abs(other.x - label.x) < (other.width + label.width) / 2)
        if (covers && !always.has(label.key)) continue
        taken.push(label)
        shown.add(label.key)
    }
    return shown
}
