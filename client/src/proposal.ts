export type Proposal = { url: string; name: string; purpose: string; host: string; local: boolean }

export function readProposal(raw: unknown): Proposal | undefined {
    const value = typeof raw === 'string' ? safe(raw) : raw
    if (!value || typeof value !== 'object' || Array.isArray(value)) return
    const item = value as Record<string, unknown>
    if (typeof item.url !== 'string' || typeof item.name !== 'string') return
    let host = ''
    let local = false
    try {
        const parsed = new URL(item.url)
        host = parsed.host
        local = parsed.protocol === 'http:' || parsed.hostname === 'localhost' || parsed.hostname.endsWith('.local')
    } catch {
        return
    }
    return {
        url: item.url,
        name: item.name,
        purpose: typeof item.purpose === 'string' ? item.purpose : '',
        host,
        local,
    }
}

export function proposedConnection(raw: unknown): string | undefined {
    const value = typeof raw === 'string' ? safe(raw) : raw
    if (!value || typeof value !== 'object' || Array.isArray(value)) return
    const id = (value as Record<string, unknown>).connectionId
    return typeof id === 'string' ? id : undefined
}

function safe(text: string) {
    try { return JSON.parse(text) as unknown } catch { return undefined }
}
