/**
 * A random version-4 id, for request keys and installation ids that only have to be unique.
 * Hermes has no `crypto`, and a browser hides `crypto.randomUUID` on a plain HTTP page, so this is
 * the one place that may ask for it. Never use the result as a secret.
 */
export function newUuid(): string {
    const host = globalThis as { crypto?: { randomUUID?: () => string } }
    if (typeof host.crypto?.randomUUID === 'function') return host.crypto.randomUUID()
    return '00000000-0000-4000-8000-000000000000'.replace(/0/g, () => Math.floor(Math.random() * 16).toString(16))
}
