// A skill from outside is fetched, shown in full, and kept only as it was shown.

import type { SkillDetail, SkillFile } from './skills.ts'

/** Where a skill is read from. A file stays with the handler that chose it. */
export type SkillSource = { link: string } | { file: string } | { extension: string; part: number }

/** One skill in a source that holds several. One with a problem cannot be picked. */
export type FoundSkill = {
    folder: string
    name: string | null
    description: string | null
    problem: string | null
}
/** A file that is not text has none to show. */
export type ReviewedFile = SkillFile & { text: string | null }
export type FileChange = { path: string; change: 'added' | 'changed' | 'removed' }
export type ReviewedSkill = {
    folder: string
    name: string
    description: string
    document: string
    files: ReviewedFile[]
    hiddenCharacters: number
    license: string | null
    compatibility: string | null
    asksFor: string[]
    needs: string[]
    /** The skill with this name that the import would replace. */
    replaces: { trusted: boolean; document: string; changes: FileChange[] } | null
}
export type SkillReview = {
    cameFrom: string
    commit: string | null
    found: FoundSkill[]
    skills: ReviewedSkill[]
    /** Names exactly what was shown. An import sends it back. */
    reviewed: string
}
/** Either the skills kept, or a new review when something changed since the last one. */
export type SkillImported = { skills: SkillDetail[]; review: SkillReview | null }

export const mostPicked = 50
export const binaryFile = 'This file is not text, so it cannot be shown.'

export function asksForLine(tools: string[]) {
    return `Asks for: ${tools.join(', ')}. Importing it grants none of them.`
}

export function hiddenLine(count: number) {
    return count === 1 ? '1 hidden character is shown as its code.'
        : `${count.toLocaleString()} hidden characters are shown as their codes.`
}

/** What keeping it would do to the skill that already has its name. */
export function replacementLine({ name, replaces }: ReviewedSkill) {
    if (!replaces) return
    if (!replaces.changes.length) return `${name} is already in this space with the same files.`
    return replaces.trusted ? `This replaces ${name}, which a person here wrote.` : `This replaces ${name}.`
}

export const changeWords: Record<FileChange['change'], string> = { added: 'Added', changed: 'Changed', removed: 'Removed' }
