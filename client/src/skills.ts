// A skill is a SKILL.md kept by the server. These are the parts the screens show and edit.

/** Where a skill came from. A name is null once its bot or person cannot be read here. */
export type SkillOrigin = {
    source: 'person' | 'bot' | 'import'
    bot: string | null
    person: string | null
    at: string | null
    cameFrom: string | null
    commit: string | null
}
export type SkillFile = { path: string; size: number }
/** A skill that is not trusted reaches a bot as reference material and never as instructions. */
type Kept = { trusted: boolean; missingKeys: string[] }
export type SkillSummary = Kept & {
    id: string; name: string; description: string; botCount: number; origin: SkillOrigin
}
/** A null limit means the server sets none. */
export type SkillLibrary = {
    skills: SkillSummary[]
    maxCharacters: number | null
    maxSkills: number | null
    botsMayPropose: boolean
    /** Whether this server lets a space turn that on. */
    botsMayProposeAllowed: boolean
}
export type SkillDetail = Kept & {
    id: string
    name: string
    description: string
    steps: string
    document: string
    botIds: string[]
    updatedAt: string
    origin: SkillOrigin
    files: SkillFile[]
}
export type BotSkill = Kept & {
    id: string
    name: string
    description: string
    /** The tools the bot needs for an imported skill and does not have. */
    missingTools: string[]
}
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
export function skillSwitches<Skill extends { id: string }>(library: Skill[], current: BotSkills) {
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

/** Where a skill came from, in one line. Nothing for one a person here wrote. */
export function originLine({ source, bot, person, at, cameFrom }: SkillOrigin) {
    if (source === 'import') return 'From ' + (cameFrom ?? 'outside this space')
    if (source !== 'bot') return
    const when = at ? ' on ' + dateOf(at) : ''
    return `Proposed by ${bot ?? 'a bot'}, approved by ${person ?? 'a former member'}${when}`
}

export function importedLine({ source, person, at }: SkillOrigin) {
    if (source === 'import') return `Imported by ${person ?? 'a former member'}${at ? ' on ' + dateOf(at) : ''}`
}

function dateOf(iso: string) {
    return new Date(iso).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
}

export function keysNeeded(keys: string[]) {
    return keys.length ? 'Needs ' + keys.join(', ') : undefined
}

export function fileSize(bytes: number) {
    if (bytes < 1024) return bytes === 1 ? '1 byte' : bytes + ' bytes'
    const [size, unit] = bytes < 1024 * 1024 ? [bytes / 1024, 'KB'] : [bytes / 1024 / 1024, 'MB']
    return (size < 10 ? Math.round(size * 10) / 10 : Math.round(size)) + ' ' + unit
}

const toolTitles: Record<string, string> = {
    'skill.load_imported': 'Read an imported skill',
    'skill.read_file': 'Read a file of an imported skill',
    'skill.run_script': 'Run a script of an imported skill',
}

export function toolTitle(name: string) {
    return toolTitles[name] ?? name
}
