// Contract v1 projects: project ProjectSummary, ThreadSummary, and ProjectFileResponse
// into the shapes App, Options, and ProjectView already read. Paths use the session
// space. Assigned bot ids stay on the project; empty or null means any active bot.

import type { Project, StoredFile, Thread } from './client.ts'
import { isUuid } from './attachmentBounds.ts'
import { projectThreads } from './view.ts'

const emptyId = '00000000-0000-0000-0000-000000000000'
const maxName = 200
const maxDescription = 500
const maxInstructions = 32_000

export type ProjectFileEntry = {
    file: StoredFile
    uploadedAt: string
}

export class ProjectProblem extends Error {
    readonly status: number
    readonly code: string
    constructor(message: string, status = 0, code = '') {
        super(message)
        this.name = 'ProjectProblem'
        this.status = status
        this.code = code
    }
}

export function projectIdOf(args: Record<string, unknown>): string {
    const value = args.project
    if (typeof value !== 'string' || !isUuid(value) || value === emptyId) {
        throw new ProjectProblem('Choose a project of this space.')
    }
    return value
}

export function createBodyOf(args: Record<string, unknown>): {
    name: string
    description: string | null
    instructions: string | null
    botIds: string[] | null
} {
    return {
        name: nameOf(args.name, true) as string,
        description: optionalText(args.description, maxDescription, 'Keep the description to 500 characters or fewer.'),
        instructions: optionalText(args.instructions, maxInstructions, 'Keep the instructions under 32000 characters.'),
        botIds: optionalBotIds(args.botIds),
    }
}

export function editBodyOf(args: Record<string, unknown>): {
    name: string | null
    description: string | null
    instructions: string | null
    botIds: string[] | null
    knowledgeBaseId?: string | null
} {
    return {
        name: args.name === undefined ? null : (nameOf(args.name, true) as string),
        description: args.description === undefined ? null : textOf(args.description, maxDescription, 'Keep the description to 500 characters or fewer.'),
        instructions:
            args.instructions === undefined ? null : textOf(args.instructions, maxInstructions, 'Keep the instructions under 32000 characters.'),
        botIds: args.botIds === undefined ? null : botIdsOf(args.botIds),
        // Left out keeps the base, and null takes it away.
        ...(args.knowledgeBaseId !== undefined && { knowledgeBaseId: knowledgeBaseOf(args.knowledgeBaseId) }),
    }
}

function knowledgeBaseOf(value: unknown): string | null {
    if (value === null) return null
    if (typeof value === 'string' && isUuid(value) && value !== emptyId) return value
    throw new ProjectProblem('Choose a knowledge base that is still in this space.')
}

export function readProjects(value: unknown): Project[] {
    if (!Array.isArray(value)) throw unreadable('projects')
    return value.map(readProject)
}

export function readProject(value: unknown): Project {
    const record = objectOf(value, 'project')
    const project: Project = {
        id: uuidOf(record.id, 'id'),
        name: requiredText(record.name, 'name'),
        description: typeof record.description === 'string' ? record.description : '',
        instructions: requiredText(record.instructions, 'instructions', true),
    }
    if (typeof record.showProjectBoards === 'boolean') project.showProjectBoards = record.showProjectBoards
    if (typeof record.boardsAllowed === 'boolean') project.boardsAllowed = record.boardsAllowed
    if (typeof record.boardEnabled === 'boolean' || record.boardEnabled === null)
        project.boardEnabled = record.boardEnabled
    if (typeof record.hasBoardHistory === 'boolean') project.hasBoardHistory = record.hasBoardHistory
    if (typeof record.closedAt === 'string' || record.closedAt === null) project.closedAt = record.closedAt
    if (typeof record.status === 'string' || record.status === null) project.status = record.status
    const botIds = readBotIds(record.botIds)
    if (botIds) project.botIds = botIds
    if (record.knowledgeBaseId !== undefined)
        project.knowledgeBaseId = record.knowledgeBaseId === null ? null : uuidOf(record.knowledgeBaseId, 'knowledgeBaseId')
    return project
}

export function readProjectThreads(value: unknown, projectId: string): Thread[] {
    const threads = projectThreads(value)
    for (const thread of threads) {
        if (thread.projectId && thread.projectId !== projectId) throw unreadable('project')
        if (!thread.projectId) thread.projectId = projectId
    }
    return threads
}

export function readProjectFiles(value: unknown, projectId: string): ProjectFileEntry[] {
    if (!Array.isArray(value)) throw unreadable('files')
    return value.map((item) => readProjectFile(item, projectId))
}

export function readProjectFile(value: unknown, projectId: string): ProjectFileEntry {
    const record = objectOf(value, 'file')
    if (typeof record.projectId === 'string' && record.projectId !== projectId) throw unreadable('project')
    if (typeof record.uploadedAt !== 'string' || !record.uploadedAt) throw unreadable('uploadedAt')
    return { file: readStoredFile(record.file), uploadedAt: record.uploadedAt }
}

function readStoredFile(value: unknown): StoredFile {
    const record = objectOf(value, 'file')
    const file: StoredFile = {
        id: uuidOf(record.id, 'id'),
        name: requiredText(record.name, 'name'),
        size: whole(record.size, 'size'),
        contentType: typeof record.contentType === 'string' ? record.contentType : '',
        kind: typeof record.kind === 'string' ? record.kind : '',
    }
    const width = optionalWhole(record.width)
    const height = optionalWhole(record.height)
    if (width) file.width = width
    if (height) file.height = height
    if (typeof record.caption === 'string' && record.caption) file.caption = record.caption
    return file
}

function readBotIds(value: unknown): string[] | undefined {
    if (value == null) return undefined
    if (!Array.isArray(value)) throw unreadable('botIds')
    if (value.length === 0) return undefined
    return value.map((item) => uuidOf(item, 'botIds'))
}

function optionalBotIds(value: unknown): string[] | null {
    if (value === undefined) return null
    return botIdsOf(value)
}

function botIdsOf(value: unknown): string[] {
    if (!Array.isArray(value)) throw new ProjectProblem('Choose bots that are still in this space.')
    return value.map((item) => {
        if (typeof item !== 'string' || !isUuid(item) || item === emptyId) {
            throw new ProjectProblem('Choose bots that are still in this space.')
        }
        return item
    })
}

function nameOf(value: unknown, required: boolean): string | null {
    if (value === undefined || value === null) {
        if (required) throw new ProjectProblem('Give the project a name of up to 200 characters.')
        return null
    }
    if (typeof value !== 'string') throw new ProjectProblem('Give the project a name of up to 200 characters.')
    const name = value.trim()
    if (!name || name.length > maxName) throw new ProjectProblem('Give the project a name of up to 200 characters.')
    return name
}

function optionalText(value: unknown, max: number, problem: string): string | null {
    if (value === undefined) return null
    return textOf(value, max, problem)
}

function textOf(value: unknown, max: number, problem: string): string {
    if (typeof value !== 'string') throw new ProjectProblem(problem)
    if (value.length > max) throw new ProjectProblem(problem)
    return value
}

function objectOf(value: unknown, name: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(name)
    return value as Record<string, unknown>
}

function requiredText(value: unknown, field: string, allowEmpty = false): string {
    if (typeof value !== 'string' || (!allowEmpty && !value)) throw unreadable(field)
    return value
}

function uuidOf(value: unknown, field: string): string {
    if (typeof value !== 'string' || !isUuid(value) || value === emptyId) throw unreadable(field)
    return value
}

function whole(value: unknown, field: string): number {
    const parsed = optionalWhole(value)
    if (parsed === undefined || parsed < 0) throw unreadable(field)
    return parsed
}

function optionalWhole(value: unknown): number | undefined {
    if (value === null || value === undefined) return undefined
    if (typeof value === 'number' && Number.isSafeInteger(value)) return value
    if (typeof value === 'string' && /^(0|[1-9]\d*)$/.test(value)) {
        const parsed = Number(value)
        return Number.isSafeInteger(parsed) ? parsed : undefined
    }
    throw unreadable('size')
}

function unreadable(field: string): ProjectProblem {
    return new ProjectProblem(`The server’s ${field} could not be read.`)
}
