export type CatalogEntry = {
    id: string
    name: string
    purpose: string
    publisher: string
    homepage: string
    auth: 'none' | 'header' | 'oauth'
    credentialScope: 'space' | 'per_user'
    headerName: string | null
    headerHint: string | null
    knownTools: { name: string; purpose: string }[]
    source: 'drover' | 'operator'
    connected: boolean
    host: string | null
}

export type ConnectOffer = {
    toolCallId: string
    entryId: string
    name: string
    purpose: string
    publisher: string
    host: string
    auth: string
    reason: string
}

export function readConnectOffer(toolCallId: string, result: unknown): ConnectOffer | undefined {
    const value = typeof result === 'string' ? safe(result) : result
    if (!value || typeof value !== 'object' || Array.isArray(value)) return
    const item = value as Record<string, unknown>
    if (item.repeat === true || typeof item.error === 'string') return
    if (typeof item.entryId !== 'string' || typeof item.name !== 'string') return
    return {
        toolCallId,
        entryId: item.entryId,
        name: item.name,
        purpose: typeof item.purpose === 'string' ? item.purpose : '',
        publisher: typeof item.publisher === 'string' ? item.publisher : '',
        host: typeof item.host === 'string' ? item.host : '',
        auth: typeof item.auth === 'string' ? item.auth : 'none',
        reason: typeof item.reason === 'string' ? item.reason : '',
    }
}

function safe(text: string) {
    try { return JSON.parse(text) as unknown } catch { return undefined }
}

export function readCatalog(value: unknown): CatalogEntry[] {
    if (!Array.isArray(value)) throw new Error('The server’s tool catalog could not be read.')
    return value.map(readEntry)
}

function readEntry(value: unknown): CatalogEntry {
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw new Error('The server’s tool catalog could not be read.')
    }
    const item = value as Record<string, unknown>
    if (typeof item.id !== 'string' || typeof item.name !== 'string' || typeof item.purpose !== 'string') {
        throw new Error('The server’s tool catalog could not be read.')
    }
    if (item.auth !== 'none' && item.auth !== 'header' && item.auth !== 'oauth') {
        throw new Error('The server’s tool catalog could not be read.')
    }
    return {
        id: item.id,
        name: item.name,
        purpose: item.purpose,
        publisher: typeof item.publisher === 'string' ? item.publisher : '',
        homepage: typeof item.homepage === 'string' ? item.homepage : '',
        auth: item.auth,
        credentialScope: item.credentialScope === 'per_user' ? 'per_user' : 'space',
        headerName: typeof item.headerName === 'string' ? item.headerName : null,
        headerHint: typeof item.headerHint === 'string' ? item.headerHint : null,
        knownTools: Array.isArray(item.knownTools)
            ? item.knownTools.flatMap((tool) => {
                if (!tool || typeof tool !== 'object') return []
                const row = tool as Record<string, unknown>
                return typeof row.name === 'string' && typeof row.purpose === 'string'
                    ? [{ name: row.name, purpose: row.purpose }]
                    : []
            })
            : [],
        source: item.source === 'operator' ? 'operator' : 'drover',
        connected: item.connected === true,
        host: typeof item.host === 'string' ? item.host : null,
    }
}
