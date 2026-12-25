export type StarterListing = { id: string; name: string; purpose: string }

export type StarterPreview = StarterListing & {
    instructions: string
    skill: { name: string; description: string; steps: string }
    routine: { cron: string; timeZone: string; prompt: string; threadMode: string; enabled: boolean }
}

export function readStarterListing(value: unknown): StarterListing[] {
    if (!Array.isArray(value)) throw new Error('The server’s starter templates could not be read.')
    return value.map((item) => {
        if (!item || typeof item !== 'object') throw new Error('The server’s starter templates could not be read.')
        const row = item as Record<string, unknown>
        if (typeof row.id !== 'string' || typeof row.name !== 'string' || typeof row.purpose !== 'string') {
            throw new Error('The server’s starter templates could not be read.')
        }
        return { id: row.id, name: row.name, purpose: row.purpose }
    })
}

export function readStarterPreview(value: unknown): StarterPreview {
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw new Error('The server’s starter template could not be read.')
    }
    const row = value as Record<string, unknown>
    const skill = row.skill
    const routine = row.routine
    if (
        typeof row.id !== 'string' || typeof row.name !== 'string' || typeof row.purpose !== 'string'
        || typeof row.instructions !== 'string' || !skill || typeof skill !== 'object' || Array.isArray(skill)
        || !routine || typeof routine !== 'object' || Array.isArray(routine)
    ) {
        throw new Error('The server’s starter template could not be read.')
    }
    const skillRow = skill as Record<string, unknown>
    const routineRow = routine as Record<string, unknown>
    if (
        typeof skillRow.name !== 'string' || typeof skillRow.description !== 'string' || typeof skillRow.steps !== 'string'
        || typeof routineRow.cron !== 'string' || typeof routineRow.timeZone !== 'string'
        || typeof routineRow.prompt !== 'string' || typeof routineRow.threadMode !== 'string'
    ) {
        throw new Error('The server’s starter template could not be read.')
    }
    return {
        id: row.id,
        name: row.name,
        purpose: row.purpose,
        instructions: row.instructions,
        skill: { name: skillRow.name, description: skillRow.description, steps: skillRow.steps },
        routine: {
            cron: routineRow.cron,
            timeZone: routineRow.timeZone,
            prompt: routineRow.prompt,
            threadMode: routineRow.threadMode,
            enabled: routineRow.enabled === true,
        },
    }
}
