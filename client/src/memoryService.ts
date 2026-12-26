// The memory service this server uses beside a bot's own notes. Its name always comes from the server.

export type MemoryService = {
    name: string
    working: boolean
    /** It has no models to learn with. */
    waiting?: true
    /** The person's lead is given what it learns with this bot too. */
    leadRecalls?: true
}

export function readMemoryService(value: unknown): MemoryService | null {
    if (!value || typeof value !== 'object') return null
    const { name, working, waiting, leadRecalls } = value as Record<string, unknown>
    if (typeof name !== 'string' || !name) return null
    return {
        name, working: working !== false,
        ...(waiting === true && { waiting }), ...(leadRecalls === true && { leadRecalls }),
    }
}

/** What the bot editor shows, or nothing when the server has no service or the bot keeps no notes. */
export function serviceWords(service: MemoryService | null | undefined, memoryOn: boolean) {
    if (!service || !memoryOn) return null
    const { name, working, waiting, leadRecalls } = service
    const lead = leadRecalls ? ' Your lead bot can recall it too, unless you keep these chats private.' : ''
    return {
        label: `Learn from conversations with ${name}`,
        about: `Your messages and this bot’s replies in private conversations are sent to ${name}. Deleting a conversation removes it there too.${lead}`,
        silent: !working ? `${name} isn’t answering right now. This bot still works and still keeps its own notes.`
            : waiting ? `${name} is waiting for models, so it isn’t learning yet. The server owner chooses them in Settings.`
                : '',
    }
}
