import type { GitAccount, GitAccessLevel, GitBotAccessInput } from './gitConnections.ts'

export type GrantDraft = {
    botId: string
    access: GitAccessLevel | 'off'
    all: boolean
    repositories: string[]
}

export function grantDraft(account: GitAccount, botId: string): GrantDraft {
    const saved = account.bots.find(item => item.botId === botId)
    return {
        botId,
        access: saved?.access ?? 'off',
        all: !!saved && !saved.repositories.length,
        repositories: saved?.repositories ?? [],
    }
}

// The API replaces all rows and interprets an empty repository list as unrestricted.
export function changedGrants(account: GitAccount, draft: GrantDraft): GitBotAccessInput[] | null {
    if (!draft.botId) return null
    const saved = grantDraft(account, draft.botId)
    const bots = account.bots.filter(item => item.botId !== draft.botId)
        .map(({ botId, access, repositories }) => ({ botId, access, repositories }))
    if (draft.access === 'off') return saved.access === 'off' ? null : bots
    if (account.usesPersonalAccess && draft.access !== 'write') return null
    const access = draft.access
    const all = account.usesPersonalAccess || draft.all
    if (!all && (!draft.repositories.length || draft.repositories.some(name => !name.trim()))) return null
    const repositories = all ? [] : draft.repositories
    if (saved.access === access && saved.repositories.length === repositories.length &&
        saved.repositories.every(name => repositories.includes(name))) return null
    return [...bots, { botId: draft.botId, access, repositories }]
}
