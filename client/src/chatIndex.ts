import type { Bot, Thread } from './client'

export function inbox(bots: Bot[], threads: Thread[], query: string) {
    const names = new Map(bots.map((b) => [b.id, b]))
    const visited = new Set<string>()
    type Item = {
        id: string
        title: string
        detail: string
        bot?: Bot
        thread?: Thread
        status?: string
    }
    const rows: Item[] = []
    const match = query.trim().toLowerCase()
    for (const t of [...threads].sort(
        (a, b) => Date.parse(b.lastActivityAt) - Date.parse(a.lastActivityAt),
    )) {
        const bot = names.get(t.botId)
        if (t.isMain) visited.add(t.botId)
        const title = t.isMain ? bot?.name || 'Main chat' : t.title || (t.isYours ? 'New chat' : 'Side chat')
        const detail = t.isMain ? bot?.purpose || bot?.handle || '' : bot?.name || ''
        if (![title, detail, bot?.handle].join(' ').toLowerCase().includes(match)) continue
        const status = stateOf(t)
        rows.push({ id: t.id, title, detail, bot, thread: t, status })
    }
    for (const b of bots) {
        if (visited.has(b.id) || ![b.name, b.purpose, b.handle].join(' ').toLowerCase().includes(match))
            continue
        rows.push({ id: b.id, bot: b, title: b.name, detail: b.purpose || b.handle })
    }
    return rows
}

export function activityTime(value: string, now: Date) {
    const when = new Date(value)
    if (!Number.isFinite(when.getTime())) return ''
    if (now.toDateString() === when.toDateString())
        return when.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', hour12: true })
    return when.toLocaleDateString(
        undefined,
        when.getFullYear() === now.getFullYear()
            ? { month: 'short', day: 'numeric' }
            : { year: 'numeric', month: 'short', day: 'numeric' },
    )
}

export type SidePage = { chats: Thread[]; older?: { lastActivityAt: string; id: string } }
export function removable(t: Thread) {
    return !t.isShared && !t.isMain && !t.activeRunId
}
export function stateOf(t: Thread) {
    return t.attention?.waitingForYou
        ? 'Approval'
        : t.activeRunId
          ? 'Working'
          : t.attention?.failed
            ? 'Failed'
            : t.attention?.hasNew
              ? 'New'
              : t.isShared
                ? 'Shared'
                : undefined
}

export type ChatRow = ReturnType<typeof inbox>[number]
type BotPosition = { bot: Bot; depth: number }
export type ListedChat = ChatRow & {
    heading?: string
    depth: number
    detailText: string
    statusText?: string
}

export function chatSections(rows: ChatRow[], tree: BotPosition[]): ListedChat[] {
    const positions = new Map(tree.map((item, index) => [item.bot.id, { index, depth: item.depth }]))
    const waiting: ChatRow[] = [],
        failed: ChatRow[] = [],
        unread: ChatRow[] = [],
        working: ChatRow[] = [],
        crew: ChatRow[] = [],
        yours: ChatRow[] = [],
        side: ChatRow[] = []
    for (const row of rows) {
        const attention = row.thread?.attention
        if (attention?.waitingForYou) waiting.push(row)
        else if (attention?.failed) failed.push(row)
        else if (attention?.hasNew) unread.push(row)
        else if (row.thread?.isYours) yours.push(row)
        else if (row.thread?.activeRunId) working.push(row)
        else if (!row.thread || row.thread.isMain) crew.push(row)
        else side.push(row)
    }
    const rank = (row: ChatRow) => positions.get(row.bot?.id ?? '')?.index ?? tree.length
    crew.sort((a, b) => rank(a) - rank(b))
    const result: ListedChat[] = []
    const groups: [string, ChatRow[]][] = []
    // Children precede their parent's side chats, keeping each subtree together.
    const byBot = new Map<string, ChatRow[]>()
    for (const row of side) {
        const key = row.thread!.botId
        const chats = byBot.get(key) ?? []
        chats.push(row)
        byBot.set(key, chats)
    }
    function append(group: string, row: ChatRow) {
        const last = groups.at(-1)
        if (last?.[0] === group) last[1].push(row)
        else groups.push([group, [row]])
    }
    function sides(id: string) {
        const chats = byBot.get(id)
        if (chats) groups.push(['Side chats', chats])
        byBot.delete(id)
    }
    function priority(group: string, rows: ChatRow[]) {
        for (const row of rows) {
            append(group, row)
            if (row.thread?.isMain) sides(row.thread.botId)
        }
    }
    priority('Needs attention', [...waiting, ...failed, ...unread])
    priority('Working', working)
    const parents: BotPosition[] = []
    function close(depth: number) {
        while (parents.length && parents[parents.length - 1].depth >= depth) {
            sides(parents.pop()!.bot.id)
        }
    }
    for (const row of crew) {
        const position = tree[rank(row)]
        close(position?.depth ?? 0)
        append('Bots', row)
        if (position) parents.push(position)
    }
    close(0)
    for (const chats of byBot.values()) groups.push(['Side chats', chats])
    groups.push(['Your chats', yours])
    const multiple = groups.filter(([, items]) => items.length).length > 1
    // Side chats sit inside a section, so the rows after them are not a new one.
    let section: string | undefined
    for (const [at, [group, items]] of groups.entries()) {
        const inline = group === 'Side chats' && groups[at + 1]?.[0] !== 'Your chats'
        const heading = !inline && group !== section && (multiple || group === 'Your chats' || group === 'Needs attention')
            ? group : undefined
        if (heading) section = heading
        items.forEach((row, index) => {
            const paused = row.bot?.status === 'paused'
            const state = row.status === 'Approval' ? 'Waiting for you' : row.status
            const statusText =
                [state, paused ? 'Paused' : undefined].filter(Boolean).join(', ') || undefined
            const depth = (group === 'Bots' || group === 'Side chats')
                ? (positions.get(row.bot?.id ?? '')?.depth ?? 0) + Number(group === 'Side chats') : 0
            const parent = group === 'Bots' && depth && row.bot?.parentBotId ? positions.get(row.bot.parentBotId) : undefined
            const detailText = parent ? 'Reports to ' + tree[parent.index].bot.name : row.detail
            result.push({
                ...row,
                detailText,
                statusText,
                depth,
                heading: index ? undefined : heading,
            })
        })
    }
    return result
}
