// The memory service this server uses beside a bot's own notes. Its name always comes from the server.

export type MemoryService = { name: string; working: boolean }

export function readMemoryService(value: unknown): MemoryService | null {
    if (!value || typeof value !== 'object') return null
    const { name, working } = value as Record<string, unknown>
    return typeof name === 'string' && name ? { name, working: working !== false } : null
}

/** What the bot editor shows, or nothing when the server has no service or the bot keeps no notes. */
export function serviceWords(service: MemoryService | null | undefined, memoryOn: boolean) {
    if (!service || !memoryOn) return null
    const { name, working } = service
    return {
        label: `Learn from conversations with ${name}`,
        about: `Your messages and this bot’s replies in private conversations are sent to ${name}. Deleting a conversation removes it there too.`,
        silent: working ? '' : `${name} isn’t answering right now. This bot still works and still keeps its own notes.`,
    }
}
