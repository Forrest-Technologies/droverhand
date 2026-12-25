export type ApiOperation = {
    key: string
    method: string
    path: string
    summary: string
    supported: boolean
    claimsReadOnly: boolean
    problem: string | null
    picked: boolean
    sensitivity: 'read' | 'write'
}

export type ApiPreview = {
    title: string
    servers: string[]
    headerName: string | null
    operations: ApiOperation[]
}

export function readApiPreview(value: unknown): ApiPreview {
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw new Error('The server’s API description could not be read.')
    }
    const record = value as Record<string, unknown>
    if (!Array.isArray(record.operations)) throw new Error('The server’s API description could not be read.')
    return {
        title: typeof record.title === 'string' ? record.title : '',
        servers: Array.isArray(record.servers) ? record.servers.filter((item): item is string => typeof item === 'string') : [],
        headerName: typeof record.headerName === 'string' ? record.headerName : null,
        operations: record.operations.map(readOperation),
    }
}

function readOperation(value: unknown): ApiOperation {
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw new Error('The server’s API description could not be read.')
    }
    const item = value as Record<string, unknown>
    if (typeof item.key !== 'string' || typeof item.method !== 'string' || typeof item.path !== 'string') {
        throw new Error('The server’s API description could not be read.')
    }
    return {
        key: item.key,
        method: item.method,
        path: item.path,
        summary: typeof item.summary === 'string' ? item.summary : '',
        supported: item.supported === true,
        claimsReadOnly: item.claimsReadOnly === true,
        problem: typeof item.problem === 'string' ? item.problem : null,
        picked: item.picked === true,
        sensitivity: item.sensitivity === 'read' ? 'read' : 'write',
    }
}
