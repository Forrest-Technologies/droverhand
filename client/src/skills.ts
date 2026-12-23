// A skill is a SKILL.md kept by the server. These are the parts the screens show and edit.

export type SkillSummary = { id: string; name: string; description: string; botCount: number }
/** A null limit means the server sets none. */
export type SkillLibrary = { skills: SkillSummary[]; maxCharacters: number | null; maxSkills: number | null }
export type SkillDetail = {
    id: string
    name: string
    description: string
    steps: string
    document: string
    botIds: string[]
    updatedAt: string
}
export type BotSkill = { id: string; name: string; description: string }
export type BotSkills = { skills: BotSkill[]; maxSkills: number | null }
export type SkillFields = { name: string; description: string; steps: string }

export const nameLimit = 64
export const descriptionLimit = 1024

/** The name a person means while typing: spaces become hyphens and capitals become lowercase. */
export function skillName(typed: string) {
    return typed.toLowerCase().replace(/\s+/g, '-').replace(/[^a-z0-9-]/g, '').replace(/-{2,}/g, '-')
        .replace(/^-/, '').slice(0, nameLimit)
}

/** Names the first thing to fix, or nothing when the skill can be saved. */
export function skillNeeds(fields: SkillFields) {
    if (!fields.name) return 'Enter a name.'
    if (fields.name.endsWith('-')) return 'End the name with a letter or a number.'
    if (!fields.description.trim()) return 'Say when to use it.'
    if (!fields.steps.trim()) return 'Write the steps.'
}

/** The count is worth showing only once the limit is close. The server counts characters, not UTF-16 units. */
export function skillCount(fields: SkillFields, limit: number | null, saved?: SkillDetail) {
    if (limit === null) return
    // A saved file can hold frontmatter these fields do not show.
    const kept = saved ? [...saved.document].length - [...writtenSkill(saved)].length : 0
    const used = [...writtenSkill(fields)].length + kept
    if (used >= limit * 0.9) return { used, limit, over: used > limit }
}

// Close to the file the server writes, which has the last word on the limit.
function writtenSkill({ name, description, steps }: SkillFields) {
    return `---\nname: ${name}\ndescription: ${description.trim()}\n---\n\n${steps.trim()}\n`
}

export function botsWith(count: number) {
    return count === 0 ? 'No bots' : count === 1 ? '1 bot' : `${count} bots`
}

export function skillsOn(count: number) {
    return count === 0 ? 'No skills' : count === 1 ? '1 skill' : `${count} skills`
}

/** The switches for one bot. At the most a server allows, only the ones that are on still move. */
export function skillSwitches(library: BotSkill[], current: BotSkills) {
    const on = new Set(current.skills.map(skill => skill.id))
    const full = current.maxSkills !== null && on.size >= current.maxSkills
    return {
        full: full && library.some(skill => !on.has(skill.id))
            ? `This bot has the most skills this server allows (${current.maxSkills}).` : undefined,
        rows: library.map(skill => ({ skill, on: on.has(skill.id), locked: full && !on.has(skill.id) })),
    }
}

/** Says who loses the skill. Nothing to say when no bot has it. */
export function removalWarning(names: string[]) {
    if (!names.length) return
    return `${botsWith(names.length)} ${names.length === 1 ? 'loses' : 'lose'} it: ${names.join(', ')}.`
}
