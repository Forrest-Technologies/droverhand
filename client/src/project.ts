import type { Bot, Project } from './client'

export function projectChanges(p: Project, next: Project) {
    const result: Partial<Project> = {}
    if (p.name !== next.name.trim()) result.name = next.name.trim()
    if (p.instructions !== next.instructions) result.instructions = next.instructions
    if (p.description !== next.description) result.description = next.description
    const before = p.botIds ?? [],
        after = next.botIds ?? []
    if (before.length !== after.length || after.some((id) => !before.includes(id))) result.botIds = after
    return result
}

export function bytes(size: number) {
    if (size < 1024) return size + (size === 1 ? ' byte' : ' bytes')
    if (size < 1024 * 1024) return (size / 1024).toFixed(1) + ' KB'
    return (size / 1024 / 1024).toFixed(1) + ' MB'
}

// Mirror ThreadService.AcceptsBot only for presentation. Create and move still go
// through Drover.Client so a stale list cannot override a server decision.
export function acceptsBot(project: Project, botId: string) {
    return !project.botIds?.length || project.botIds.includes(botId)
}

export function projectChatBots(project: Project, crew: Bot[]) {
    return crew.filter((bot) => bot.status === 'active' && acceptsBot(project, bot.id))
}
