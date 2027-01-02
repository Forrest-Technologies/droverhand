import type { Bot, Project, Request, StoredFile, Thread } from './client'
import type { ProjectFileDownloadReceipt, RemovedProject, RemovedProjectFile } from './projectRemoval'

export function projectBoardOpen(project: Project) {
    return !!project.boardsAllowed && project.boardEnabled !== false
}

export function projectLanding(project: Project, cards: number, chats: number): 'Board' | 'Chats' {
    if (!projectBoardOpen(project) || project.closedAt) return projectBoardOpen(project) && cards ? 'Board' : 'Chats'
    if (cards > 0) return 'Board'
    if (chats > 0) return 'Chats'
    return 'Board'
}

export function projectChanges(p: Project, next: Project) {
    const result: Partial<Project> = {}
    if (p.name !== next.name.trim()) result.name = next.name.trim()
    if (p.instructions !== next.instructions) result.instructions = next.instructions
    if (p.description !== next.description) result.description = next.description
    const before = p.botIds ?? [],
        after = next.botIds ?? []
    if (before.length !== after.length || after.some((id) => !before.includes(id))) result.botIds = after
    if ((p.knowledgeBaseId ?? null) !== (next.knowledgeBaseId ?? null)) result.knowledgeBaseId = next.knowledgeBaseId ?? null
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

// A removed project leaves the conversations and their reading positions intact.
export function detachProject(threads: Thread[], project: string) {
    return threads.map((thread) => {
        if (thread.projectId !== project) return thread
        const { projectId, ...detached } = thread
        return detached
    })
}

export async function downloadFile(request: Request, project: string, file: StoredFile, signal: AbortSignal) {
    const saved = await request<ProjectFileDownloadReceipt>('downloadProjectFile', {
        project, file: file.id, name: file.name, signal,
    })
    if (saved?.projectId !== project || saved.fileId !== file.id || !saved.receipt) {
        throw new Error('Couldn’t verify the download. Check your saved files.')
    }
    return saved.receipt
}

export async function removeConfirmed(
    request: Request,
    project: string,
    file: StoredFile | undefined,
    signal: AbortSignal,
    includeBoard = false,
) {
    const args = { project, confirmed: true, signal, ...(includeBoard && { includeBoard }) }
    const result = file
        ? await request<RemovedProjectFile>('removeProjectFile', { ...args, file: file.id })
        : await request<RemovedProject>('removeProject', args)
    if (
        result?.projectId !== project ||
        result.removed !== true ||
        ('fileId' in result ? result.fileId : undefined) !== file?.id
    ) {
        throw new Error('Couldn’t verify the removal.')
    }
}
