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
import { botSkills, detail, fix, fixes, imported, library, proposal, review } from './skillAnswers.ts'
import type { SkillFields } from './skills.ts'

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
    'letBotsPropose',
    'skillProposal',
    'answerSkillProposal',
    'skillFixes',
    'answerSkillFix',
    'undoSkillFix',
    'chooseSkillFile',
    'reviewSkillImport',
    'importSkills',
] as const

/** Larger than any skill a server accepts by default, and still a bounded download. */
export const skillDownloadLimit = 5 * 1024 * 1024

const gone = 'That skill, bot or space is no longer available.'
const notLoaded = 'Couldn’t load skills. Try again.'
const notConfirmed = 'Couldn’t confirm the change. Reload before trying again.'

/** What to say when the server gave no reason of its own. */
const words: Record<string, { missing?: string; failed: string }> = {
    skills: { failed: notLoaded },
    skill: { failed: notLoaded },
    botSkills: { failed: notLoaded },
    skillProposal: { missing: 'This proposal is no longer available.', failed: 'Couldn’t load the proposed skill. Try again.' },
    answerSkillProposal: { missing: 'This proposal is no longer available.', failed: 'Couldn’t confirm the answer. Try again.' },
    skillFixes: { failed: 'Couldn’t check for skill fixes. Try again.' },
    answerSkillFix: { missing: 'This proposal is no longer available.', failed: 'Couldn’t confirm the answer. Try again.' },
    undoSkillFix: { missing: 'This proposal is no longer available.', failed: 'Couldn’t confirm the undo. Try again.' },
    reviewSkillImport: { missing: 'That extension or its skill is no longer available.', failed: 'Couldn’t fetch the skill. Try again.' },
    importSkills: { missing: 'That extension or its skill is no longer available.',
        failed: 'Couldn’t confirm the import. Look in Skills before trying again.' },
}

export async function handleSkills(
    http: ScopedHttp,
    action: string,
    args: Record<string, unknown> = {},
): Promise<unknown> {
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
        case 'letBotsPropose': {
            if (typeof args.on !== 'boolean') throw new Error('Choose whether bots can propose skills.')
            await call(http, action, 'PUT', 'skills/bot-proposals', { enabled: args.on })
            return null
        }
        case 'skillProposal':
            return proposal(await call(http, action, 'GET', `tool-calls/${idOf(args.call)}/skill-proposal`))
        case 'answerSkillProposal':
            return proposal(await call(http, action, 'POST', `tool-calls/${idOf(args.call)}/skill-decision`, answerOf(args)))
        case 'skillFixes':
            return fixes(await call(http, action, 'GET', `threads/${idOf(args.thread)}/skill-proposals`))
        case 'answerSkillFix':
            return fix(await call(http, action, 'POST', `skill-proposals/${idOf(args.fix)}/decision`, answerOf(args)))
        case 'undoSkillFix':
            return fix(await call(http, action, 'POST', `skill-proposals/${idOf(args.fix)}/undo`))
        case 'reviewSkillImport':
            return review(await call(http, action, 'POST', 'skills/import/review', sourceOf(args)))
        case 'importSkills': {
            const body = { ...sourceOf(args), reviewed: args.reviewed }
            return imported(await call(http, action, 'POST', 'skills/import', body))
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

async function call(http: ScopedHttp, action: string, method: string, path: string, body?: object) {
    if (!http.spaceId) throw new Error('Choose a space first.')
    try {
        const result = await http.request(method, `/api/spaces/${encodeURIComponent(http.spaceId)}/${path}`, body)
        if (result.status >= 200 && result.status < 300) return result.value
        throw new ApiError(result.status, `The server refused the request (${result.status}).`)
    } catch (error) {
        const status = error instanceof ApiError ? error.status : 0
        throw refusalOf(action, status, error)
    }
}

/** The server's own sentence is kept for a refusal, because it names the limit or the field to fix. */
export function refusalOf(action: string, status: number, error: unknown) {
    const { missing = gone, failed = notConfirmed } = words[action] ?? {}
    if (status === 401) return new ApiError(401, 'Sign in before continuing.')
    if (status === 403) return new ApiError(403, 'Only an owner or admin can change skills.')
    if (status === 404) return new ApiError(404, missing)
    return status >= 400 && status < 500 ? error : new ApiError(status, failed)
}

function idOf(value: unknown) {
    if (typeof value !== 'string' || !isUuid(value)) throw new Error('That proposal is no longer available.')
    return value
}

function answerOf(args: Record<string, unknown>) {
    if (typeof args.approved !== 'boolean') throw new Error('Choose whether to save the skill.')
    return args.approved ? { approved: true, ...fieldsOf(args) } : { approved: false }
}

function sourceOf({ link, extension, part, folders = [] }: Record<string, unknown>) {
    if (typeof link === 'string' && link) return { link, folders }
    if (typeof extension === 'string' && isUuid(extension)) return { extensionId: extension, part, folders }
    throw new Error('Enter a link or choose a file.')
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
