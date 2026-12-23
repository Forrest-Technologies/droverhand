// Shared TypeScript transport for skills and which bots have them.
//
// Each action sends one request with no automatic retries. The server's own sentence is kept when it
// refuses a change, because it names the limit or the field to fix.

import { isUuid } from './attachmentBounds.ts'
import type { AttachmentGateway } from './attachmentHandlers.ts'
import type { HostFileOperations } from './attachmentHost.ts'
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { botIdOf } from './botRoutines.ts'
import { saveDownload } from './conversationExport.ts'
import { ApiError } from './http.ts'
import type { BotSkill, BotSkills, SkillDetail, SkillFields, SkillLibrary, SkillSummary } from './skills.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const skillActions = [
    'skills',
    'skill',
    'botSkills',
    'createSkill',
    'updateSkill',
    'removeSkill',
    'switchSkill',
    'downloadSkill',
] as const

/** Larger than any skill a server accepts by default, and still a bounded download. */
export const skillDownloadLimit = 5 * 1024 * 1024

const reads = new Set(['skills', 'skill', 'botSkills'])
const gone = 'That skill, bot or space is no longer available.'

export async function handleSkills(
    http: ScopedHttp,
    action: string,
    args: Record<string, unknown> = {},
): Promise<SkillLibrary | SkillDetail | BotSkills | null> {
    switch (action) {
        case 'skills':
            return library(await call(http, action, 'GET', 'skills'))
        case 'skill':
            return detail(await call(http, action, 'GET', skillPath(args)))
        case 'botSkills':
            return botSkills(await call(http, action, 'GET', `bots/${botIdOf(args)}/skills`))
        case 'createSkill':
            return detail(await call(http, action, 'POST', 'skills', fieldsOf(args)))
        case 'updateSkill':
            return detail(await call(http, action, 'PUT', skillPath(args), fieldsOf(args)))
        case 'removeSkill':
            await call(http, action, 'DELETE', skillPath(args))
            return null
        case 'switchSkill': {
            if (typeof args.on !== 'boolean') throw new Error('Choose whether the bot has this skill.')
            const path = `bots/${botIdOf(args)}/${skillPath(args)}`
            await call(http, action, args.on ? 'PUT' : 'DELETE', path)
            return null
        }
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

/** Saves the archive that holds the skill's folder. Screens receive a receipt, never the bytes. */
export function downloadSkill(
    gateway: AttachmentGateway,
    files: HostFileOperations | undefined,
    args: Record<string, unknown> = {},
) {
    return saveDownload(gateway, files, {
        path: `${skillPath(args)}/download`,
        limit: skillDownloadLimit,
        cannotSave: 'This device cannot save the skill.',
        missing: gone,
        tooLarge: 'The skill is too large to save.',
        unreadable: 'The server’s skill file could not be read.',
        accepts: (type) => type === 'application/zip',
        contentType: 'application/zip',
        fallbackName: 'skill.zip',
    })
}

async function call(http: ScopedHttp, action: string, method: string, path: string, body?: SkillFields) {
    if (!http.spaceId) throw new Error('Choose a space first.')
    try {
        const result = await http.request(method, `/api/spaces/${encodeURIComponent(http.spaceId)}/${path}`, body)
        if (result.status >= 200 && result.status < 300) return result.value
        throw new ApiError(result.status, `The server refused the request (${result.status}).`)
    } catch (error) {
        const status = error instanceof ApiError ? error.status : 0
        if (status === 401) throw new ApiError(401, 'Sign in before continuing.')
        if (status === 403) throw new ApiError(403, 'Only an owner or admin can change skills.')
        if (status === 404) throw new ApiError(404, gone)
        if (status >= 400 && status < 500) throw error
        throw new ApiError(status, reads.has(action) ? 'Couldn’t load skills. Try again.'
            : 'Couldn’t confirm the change. Reload before trying again.')
    }
}

function skillPath(args: Record<string, unknown>) {
    if (typeof args.skill !== 'string' || !isUuid(args.skill)) throw new Error('Choose a skill first.')
    return `skills/${args.skill}`
}

function fieldsOf(args: Record<string, unknown>): SkillFields {
    const { name, description, steps } = args
    if (typeof name !== 'string' || typeof description !== 'string' || typeof steps !== 'string')
        throw new Error('Enter a name, when to use the skill and its steps.')
    return { name, description, steps }
}

function library(value: unknown): SkillLibrary {
    const item = record(value)
    return {
        skills: list(item.skills).map((row): SkillSummary => ({ ...skill(row), botCount: whole(record(row).botCount) })),
        maxCharacters: limit(item.maxCharacters),
        maxSkills: limit(item.maxSkills),
    }
}

function detail(value: unknown): SkillDetail {
    const item = record(value)
    return {
        ...skill(value),
        steps: words(item.steps),
        document: words(item.document),
        botIds: list(item.botIds).map(words),
        updatedAt: words(item.updatedAt),
    }
}

function botSkills(value: unknown): BotSkills {
    const item = record(value)
    return { skills: list(item.skills).map(skill), maxSkills: limit(item.maxSkills) }
}

function skill(value: unknown): BotSkill {
    const item = record(value)
    return { id: words(item.id), name: words(item.name), description: words(item.description) }
}

function record(value: unknown): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable()
    return value as Record<string, unknown>
}

function list(value: unknown): unknown[] {
    if (!Array.isArray(value)) throw unreadable()
    return value
}

function words(value: unknown): string {
    if (typeof value !== 'string') throw unreadable()
    return value
}

function whole(value: unknown): number {
    if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < 0) throw unreadable()
    return value
}

function limit(value: unknown): number | null {
    return value == null ? null : whole(value)
}

function unreadable() {
    return new ApiError(0, 'The server’s skills could not be read.')
}
