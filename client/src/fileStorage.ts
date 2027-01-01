// Contract v1 GetFileStorage, TestFileStorage and SetFileStorage. Credentials are write-only: they live in a
// draft in memory, go out in one request body and are never part of an answer.

export const storageKinds = ['local', 's3', 'azure', 'webdav'] as const
export type StorageKind = typeof storageKinds[number]

const publicFields = ['bucket', 'region', 'account', 'container', 'endpoint', 'username'] as const
export const credentialFields = ['accessKey', 'secret'] as const
export type StorageField = typeof publicFields[number] | typeof credentialFields[number]

export type FileStorage = { kind: StorageKind } & Record<typeof publicFields[number], string>
export type StorageDraft = { kind: StorageKind } & Record<StorageField, string>

export const storageNames: Record<StorageKind, string> = {
    local: 'This server',
    s3: 'Amazon S3',
    azure: 'Azure Blob Storage',
    webdav: 'WebDAV',
}

/** The fields a provider takes, in the order shown. Nothing else is sent. */
export const storageFields: Record<StorageKind, readonly StorageField[]> = {
    local: [],
    s3: ['bucket', 'region', 'accessKey', 'secret'],
    azure: ['account', 'container', 'secret'],
    webdav: ['endpoint', 'username', 'secret'],
}

export function fieldLabel(kind: StorageKind, field: StorageField): string {
    if (field === 'secret') {
        return kind === 's3' ? 'Secret access key' : kind === 'azure' ? 'Storage account key' : 'App password'
    }
    const labels = {
        bucket: 'Bucket', region: 'Region', account: 'Storage account', container: 'Container',
        endpoint: 'Collection address', username: 'Username', accessKey: 'Access key ID',
    }
    return labels[field]
}

export function isCredential(field: StorageField): boolean {
    return field === 'accessKey' || field === 'secret'
}

// These match the server's checks and are never stricter. The server still decides.
const rules: Record<StorageKind, Partial<Record<StorageField, [(value: string) => boolean, string]>>> = {
    local: {},
    s3: {
        bucket: [
            value => /^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$/.test(value) && !value.includes('..') &&
                !/^(?:[0-9]+\.){3}[0-9]+$/.test(value),
            'Use 3 to 63 lowercase letters, digits, dots or hyphens, starting and ending with a letter or digit. ' +
                'No adjacent dots or IP addresses.',
        ],
        region: [value => /^[a-z]{2}(?:-[a-z]+)+-[0-9]+$/.test(value), 'Use the bucket’s region, such as us-east-1.'],
        accessKey: [value => /^[A-Za-z0-9]+$/.test(value), 'Use letters and digits only.'],
    },
    azure: {
        account: [value => /^[a-z0-9]{3,24}$/.test(value), 'Use 3 to 24 lowercase letters or digits.'],
        container: [
            value => /^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$/.test(value) && !value.includes('--'),
            'Use 3 to 63 lowercase letters, digits or single hyphens, starting and ending with a letter or digit.',
        ],
        secret: [
            value => value.length % 4 === 0 && /^[A-Za-z0-9+/]+={0,2}$/.test(value),
            'Paste the Base64 account key without spaces.',
        ],
    },
    webdav: {
        endpoint: [
            value => /^https:\/\/[^\s/?#@\\]+(?:\/[^\s?#\\]*)?$/.test(value),
            'Use an HTTPS address without a username, password, query or fragment.',
        ],
        username: [value => !value.includes(':'), 'A username can’t contain a colon.'],
    },
}

/** What is wrong with a field someone has filled in. An empty field is only unfinished. */
export function fieldProblem(kind: StorageKind, field: StorageField, value: string): string | undefined {
    const rule = rules[kind][field]
    return value && rule && !rule[0](value) ? rule[1] : undefined
}

export function draftReady(draft: StorageDraft): boolean {
    return storageFields[draft.kind].every(
        field => !!draft[field].trim() && !fieldProblem(draft.kind, field, draft[field]),
    )
}

/** A draft of one provider. It starts from the saved public details of the same provider, never from a credential. */
export function storageDraft(saved: FileStorage | undefined, kind: StorageKind = saved?.kind ?? 'local'): StorageDraft {
    const same = saved?.kind === kind ? saved : undefined
    return {
        kind,
        bucket: same?.bucket ?? '',
        region: same?.region ?? '',
        account: same?.account ?? '',
        container: same?.container ?? '',
        endpoint: same?.endpoint ?? '',
        username: same?.username ?? '',
        accessKey: '',
        secret: '',
    }
}

export function draftChanged(draft: StorageDraft, saved: FileStorage): boolean {
    const start = storageDraft(saved)
    return (Object.keys(start) as (keyof StorageDraft)[]).some(field => draft[field] !== start[field])
}

export function withoutCredentials(draft: StorageDraft): StorageDraft {
    return { ...draft, accessKey: '', secret: '' }
}

export function storageBody(value: unknown): Record<string, string> {
    const record = objectOf(value)
    const kind = kindOf(record.kind)
    const fields = storageFields[kind].map(field => {
        const entry = record[field]
        if (typeof entry !== 'string' || !entry.trim()) {
            throw new Error('Fill in every storage field.')
        }
        return [field, entry]
    })
    return { kind, ...Object.fromEntries(fields) }
}

export function readFileStorage(value: unknown): FileStorage {
    const record = objectOf(value)
    const fields = publicFields.map(field => {
        const entry = record[field]
        if (typeof entry !== 'string') {
            throw unreadable()
        }
        return [field, entry]
    })
    return { kind: kindOf(record.kind), ...Object.fromEntries(fields) } as FileStorage
}

function kindOf(value: unknown): StorageKind {
    const kind = storageKinds.find(item => item === value)
    if (!kind) {
        throw unreadable()
    }
    return kind
}

function objectOf(value: unknown): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) {
        throw unreadable()
    }
    return value as Record<string, unknown>
}

function unreadable() {
    return new Error('The storage setting could not be read.')
}
