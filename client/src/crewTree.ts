import type { Bot } from './client'

export function crewTree(bots: Bot[]) {
    const ids = new Set(bots.map((b) => b.id))
    const children = new Map<string, Bot[]>()
    for (const bot of bots) {
        const parent = bot.parentBotId && ids.has(bot.parentBotId) ? bot.parentBotId : ''
        const group = children.get(parent) ?? []
        group.push(bot)
        children.set(parent, group)
    }
    const seen = new Set<string>()
    const result: { bot: Bot; depth: number }[] = []
    function visit(bot: Bot, depth: number) {
        if (seen.has(bot.id)) return
        seen.add(bot.id)
        result.push({ bot, depth })
        children.get(bot.id)?.forEach((child) => visit(child, depth + 1))
    }
    children.get('')?.forEach((root) => visit(root, 0))
    for (const bot of bots) visit(bot, 0)
    return result
}

export function managers(bots: Bot[], exclude?: string) {
    if (!exclude) return bots
    const parent = new Map(bots.map((b) => [b.id, b.parentBotId]))
    return bots.filter((bot) => {
        const visited = new Set<string>()
        let id: string | undefined = bot.id
        while (id) {
            if (id === exclude || visited.has(id)) return false
            visited.add(id)
            id = parent.get(id)
        }
        return true
    })
}

export type Definition = Behavior &
    ModelLimits & {
        id: string
        handle: string
        runCeilings?: import('./botDefinition.ts').RunLimitCeilings
        locks?: import('./botDefinition.ts').DefinitionLocks
        saved?: import('./botDefinition.ts').BotDefinition
        handleChosen: boolean
        followsName: boolean
        liveFace?: boolean
        character?: import('./character.ts').Character
        emoji?: string
        fileId?: string
        sheetFileId?: string
        modelConnectionId: string
        name: string
        descriptionForBots: string
        instructions: string
        model: string
        parentBotId?: string
        approvalLevel: string
        status: string
        sandboxPolicy: string
        acceptsBotRequests: boolean
        initiativeAllowed: boolean
    }
export function patch(
    bot: Definition,
    name: string,
    description: string,
    instructions: string,
    approval: string,
) {
    const result: Record<string, string> = {}
    if (bot.name !== name.trim()) result.name = name.trim()
    if (bot.descriptionForBots !== description) result.description = description
    if (bot.instructions !== instructions) result.instructions = instructions
    if (bot.approvalLevel !== approval) result.approval = approval
    return result
}

export function botModelChange(
    original: { modelConnectionId: string; model: string },
    connection: string,
    model: string,
) {
    return original.modelConnectionId === connection && original.model === model.trim()
        ? {}
        : { connection, model: model.trim() }
}

export type Behavior = {
    memoryEnabled: boolean
    acceptsBotRequests: boolean
    initiativeAllowed: boolean
    ignoresSpaceInstructions: boolean
    suggestRules: boolean
}
export function botPreferences(
    before: Behavior & { emoji?: string; fileId?: string; sheetFileId?: string },
    next: Partial<Behavior>,
    symbol: string,
) {
    const result: Partial<Behavior> & { symbol?: string } = {}
    for (const key of Object.keys(next) as (keyof Behavior)[]) {
        if (next[key] != null && next[key] !== before[key]) result[key] = next[key]
    }
    if (!before.fileId && !before.sheetFileId && (before.emoji ?? '').trim() !== symbol.trim())
        result.symbol = symbol.trim()
    return result
}

// undefined leaves the saved picture untouched. null is an explicit return to a character or symbol.
export function portraitEdit(
    bot: Pick<Definition, 'fileId' | 'sheetFileId' | 'liveFace'>,
    picture: string | null | undefined,
    symbol: string,
) {
    if (bot.sheetFileId || bot.liveFace || picture === undefined) return {}
    if (picture) return { portrait: picture, previousFile: bot.fileId }
    return bot.fileId ? { symbol: symbol.trim(), previousFile: bot.fileId } : {}
}

type ModelLimits = { temperature?: number | null; maxOutputTokens?: number | null }
export type LimitEdit = { temperature?: string; maxOutputTokens?: string }

export function modelLimits(original: ModelLimits, edit: LimitEdit) {
    const change: { temperature?: number | null; maxOutputTokens?: number | null } = {}
    const previous: ModelLimits = {}
    let problem = ''
    for (const key of ['temperature', 'maxOutputTokens'] as const) {
        const text = edit[key]?.trim()
        if (text == null) continue
        const temperature = key === 'temperature'
        const raw = temperature ? text.replace(',', '.') : text
        const value = raw === '' ? null : Number(raw)
        if (
            value !== null &&
            (temperature
                ? !/^(?:[0-9]+\.?[0-9]*|\.[0-9]+)$/.test(raw) || value > 2
                : !/^\d+$/.test(raw) || value < 1 || value > 1_000_000)
        ) {
            problem = temperature
                ? 'Enter a temperature from 0 to 2.'
                : 'Enter a whole number from 1 to 1,000,000 tokens.'
            break
        }
        if (value !== (original[key] ?? null)) {
            change[key] = value
            previous[key] = original[key] ?? null
        }
    }
    return {
        problem,
        patch: Object.keys(change).length ? { limits: change, previousLimits: previous } : {},
    }
}

export function editHandle(stored: string, input: string) {
    const handle = input.trim()
    if (stored === handle) return { invalid: false, patch: {} }
    return {
        invalid: handle.length > 100 || !/^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/.test(handle),
        patch: { handle },
    }
}

export function crewRows(bots: Bot[], wide: boolean) {
    const reports = new Map<string, number>()
    for (const { parentBotId } of bots) {
        if (parentBotId) reports.set(parentBotId, (reports.get(parentBotId) ?? 0) + 1)
    }
    const tree = crewTree(bots).map(({ bot, depth }) => ({
        bot,
        depth,
        count: reports.get(bot.id) ?? 0,
    }))
    const rows: (typeof tree)[] = []
    for (const item of tree) {
        const prev = rows.at(-1)
        if (
            wide &&
            item.depth &&
            !item.count &&
            prev?.length === 1 &&
            !prev[0].count &&
            prev[0].bot.parentBotId === item.bot.parentBotId &&
            prev[0].depth === item.depth
        ) {
            prev.push(item)
        } else {
            rows.push([item])
        }
    }
    return rows
}
