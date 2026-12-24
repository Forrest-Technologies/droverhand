// Reads the server's answers about skills into the types the screens use.

import { ApiError } from './http.ts'
import type { FoundSkill, ReviewedSkill, SkillImported, SkillReview } from './importReview.ts'
import type { ProposalKind, SkillFix, SkillProposal } from './skillProposals.ts'
import type { BotSkill, BotSkills, SkillDetail, SkillFields, SkillFile, SkillLibrary, SkillOrigin } from './skills.ts'

export function library(value: unknown): SkillLibrary {
    const item = record(value)
    return {
        skills: list(item.skills).map(row => {
            const { botCount, origin } = record(row)
            return { ...named(row), ...kept(row), botCount: whole(botCount), origin: originOf(origin) }
        }),
        maxCharacters: limit(item.maxCharacters),
        maxSkills: limit(item.maxSkills),
        botsMayPropose: item.botsMayPropose === true,
        botsMayProposeAllowed: item.botsMayProposeAllowed === true,
    }
}

export function detail(value: unknown): SkillDetail {
    const item = record(value)
    return {
        ...named(value),
        ...kept(value),
        steps: words(item.steps),
        document: words(item.document),
        botIds: list(item.botIds).map(words),
        updatedAt: words(item.updatedAt),
        origin: originOf(item.origin),
        files: orNone(item.files).map(fileOf),
    }
}

export function botSkills(value: unknown): BotSkills {
    const item = record(value)
    return {
        skills: list(item.skills).map((row): BotSkill =>
            ({ ...named(row), ...kept(row), missingTools: orNone(record(row).missingTools).map(words) })),
        maxSkills: limit(item.maxSkills),
    }
}

export function proposal(value: unknown): SkillProposal {
    const item = record(value)
    return {
        toolCallId: words(item.toolCallId),
        kind: oneOf(item.kind, ['new', 'change']),
        state: oneOf(item.state, ['waiting', 'saved', 'declined', 'closed']),
        canSave: item.canSave === true,
        skillId: wordsOrNull(item.skillId),
        values: fields(item.values),
        before: fieldsOrNull(item.before),
    }
}

export function fixes(value: unknown): SkillFix[] {
    return list(record(value).proposals).map(fix)
}

export function fix(value: unknown): SkillFix {
    const item = record(value)
    const kind = oneOf<ProposalKind | 'problem'>(item.kind, ['change', 'new', 'problem'])
    const values = fieldsOrNull(item.values)
    if (!values && kind !== 'problem') throw unreadable()
    return {
        id: words(item.id),
        kind,
        status: oneOf(item.status, ['waiting', 'applied', 'discarded', 'undone', 'closed']),
        line: words(item.line),
        skillId: wordsOrNull(item.skillId),
        values,
        before: fieldsOrNull(item.before),
        messageIds: list(item.messageIds).map(words),
        canDecide: item.canDecide === true,
        canUndo: item.canUndo === true,
        createdAt: words(item.createdAt),
    }
}

export function review(value: unknown): SkillReview {
    const item = record(value)
    return {
        cameFrom: words(item.cameFrom),
        commit: wordsOrNull(item.commit),
        found: list(item.found).map((row): FoundSkill => {
            const { folder, name, description, problem } = record(row)
            return {
                folder: words(folder), name: wordsOrNull(name),
                description: wordsOrNull(description), problem: wordsOrNull(problem),
            }
        }),
        skills: list(item.skills).map(reviewed),
        reviewed: words(item.reviewed),
    }
}

export function imported(value: unknown): SkillImported {
    const item = record(value)
    return { skills: list(item.skills).map(detail), review: item.review == null ? null : review(item.review) }
}

function reviewed(value: unknown): ReviewedSkill {
    const item = record(value)
    return {
        folder: words(item.folder),
        name: words(item.name),
        description: words(item.description),
        document: words(item.document),
        files: list(item.files).map(row => ({ ...fileOf(row), text: wordsOrNull(record(row).text) })),
        hiddenCharacters: whole(item.hiddenCharacters),
        license: wordsOrNull(item.license),
        compatibility: wordsOrNull(item.compatibility),
        asksFor: list(item.asksFor).map(words),
        needs: list(item.needs).map(words),
        replaces: item.replaces == null ? null : replaced(item.replaces),
    }
}

function replaced(value: unknown): ReviewedSkill['replaces'] {
    const item = record(value)
    return {
        trusted: item.trusted === true,
        document: words(item.document),
        changes: list(item.changes).map(row => {
            const { path, change } = record(row)
            return { path: words(path), change: oneOf(change, ['added', 'changed', 'removed']) }
        }),
    }
}

function named(value: unknown) {
    const item = record(value)
    return { id: words(item.id), name: words(item.name), description: words(item.description) }
}

// A server from before imports and proposals says nothing here. A person wrote every skill it has.
function kept(value: unknown) {
    const item = record(value)
    return { trusted: item.trusted !== false, missingKeys: orNone(item.missingKeys).map(words) }
}

function originOf(value: unknown): SkillOrigin {
    const item: Record<string, unknown> = value == null ? { source: 'person' } : record(value)
    return {
        source: oneOf(item.source, ['person', 'bot', 'import']),
        bot: wordsOrNull(item.bot),
        person: wordsOrNull(item.person),
        at: wordsOrNull(item.at),
        cameFrom: wordsOrNull(item.cameFrom),
        commit: wordsOrNull(item.commit),
    }
}

function fileOf(value: unknown): SkillFile {
    const item = record(value)
    return { path: words(item.path), size: whole(item.size) }
}

function fields(value: unknown): SkillFields {
    const item = record(value)
    return { name: words(item.name), description: words(item.description), steps: words(item.steps) }
}

function fieldsOrNull(value: unknown) {
    return value == null ? null : fields(value)
}

function record(value: unknown): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable()
    return value as Record<string, unknown>
}

function list(value: unknown): unknown[] {
    if (!Array.isArray(value)) throw unreadable()
    return value
}

function orNone(value: unknown) {
    return value == null ? [] : list(value)
}

function words(value: unknown): string {
    if (typeof value !== 'string') throw unreadable()
    return value
}

function wordsOrNull(value: unknown) {
    return value == null ? null : words(value)
}

function oneOf<Word extends string>(value: unknown, choices: readonly Word[]): Word {
    const found = choices.find(choice => choice === value)
    if (!found) throw unreadable()
    return found
}

function whole(value: unknown): number {
    if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < 0) throw unreadable()
    return value
}

function limit(value: unknown): number | null {
    return value == null ? null : whole(value)
}

export function unreadable() {
    return new ApiError(0, 'The server’s skills could not be read.')
}
