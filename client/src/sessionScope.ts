import { parseOrigin } from './origin.ts'

/** The origin, person, and space a credential or in-flight call is bound to. */
export type SessionScope = {
    origin: string
    userId: string
    email: string
    spaceId: string
    generation: number
}

export type SessionHold = {
    origin: string
    userId: string | null
    spaceId: string | null
    generation: number
}

/** Last origin that completed a sign-in or restore. The value is the origin, never a token. */
export function originKey(): string {
    return 'drover.native.origin'
}

export function sameSessionScope(left: SessionScope, right: SessionScope): boolean {
    return (
        left.origin === right.origin &&
        left.userId === right.userId &&
        left.email === right.email &&
        left.spaceId === right.spaceId &&
        left.generation === right.generation
    )
}

export function readSessionScope(session: {
    origin: string | null
    person: { userId: string; email: string } | null
    spaceId: string | null
    generation: number
}): SessionScope | null {
    if (!session.origin || !session.person || !session.spaceId) return null
    if (!session.person.userId || !session.person.email) return null
    if (!Number.isSafeInteger(session.generation) || session.generation < 0) return null
    return {
        origin: session.origin,
        userId: session.person.userId,
        email: session.person.email,
        spaceId: session.spaceId,
        generation: session.generation,
    }
}

export function captureHold(session: {
    origin: string | null
    person: { userId: string } | null
    spaceId: string | null
    generation: number
}): SessionHold | null {
    if (!session.origin) return null
    return {
        origin: session.origin,
        userId: session.person?.userId ?? null,
        spaceId: session.spaceId,
        generation: session.generation,
    }
}

export function holdMatches(
    session: {
        origin: string | null
        person: { userId: string } | null
        spaceId: string | null
        generation: number
    },
    hold: SessionHold,
): boolean {
    if (session.origin !== hold.origin) return false
    if ((session.person?.userId ?? null) !== hold.userId) return false
    if (session.spaceId !== hold.spaceId) return false
    return session.generation === hold.generation
}

export function assertHold(
    session: {
        origin: string | null
        person: { userId: string } | null
        spaceId: string | null
        generation: number
    },
    hold: SessionHold,
) {
    if (session.origin !== hold.origin) throw new Error('The server changed before the request was sent.')
    if ((session.person?.userId ?? null) !== hold.userId) throw new Error('This request belongs to another account.')
    if (session.spaceId !== hold.spaceId || session.generation !== hold.generation) {
        throw new Error('The session changed. Try again.')
    }
}

export function parseStoredOrigin(value: string | null): string | null {
    if (!value) return null
    try {
        const parsed = parseOrigin(value)
        return parsed === value ? parsed : null
    } catch {
        return null
    }
}

export function pageOriginOf(explicit?: string): string | null {
    if (typeof explicit === 'string' && explicit.trim()) return parseOrigin(explicit)
    const location = (globalThis as { location?: { origin?: string } }).location
    if (!location?.origin || location.origin === 'null') return null
    try {
        return parseOrigin(location.origin)
    } catch {
        return null
    }
}
