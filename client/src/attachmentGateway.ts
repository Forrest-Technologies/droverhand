// Builds the attachment gateway from the live session. `authorize` is a narrow
// optional capability: #1839 adds session.authorize(scope, method). Until that
// lands, a missing mint fails closed and never invents credentials.

import type {
    AttachmentAuthorization,
    AttachmentFetch,
    AttachmentGateway,
} from './attachmentHandlers.ts'
import type { AttachmentScope } from './attachmentBounds.ts'

export type AttachmentAuthorize = (
    scope: AttachmentScope,
    method: string,
) => Promise<AttachmentAuthorization | null>

export type AttachmentSession = {
    readonly origin: string | null
    readonly person: { userId: string; email: string } | null
    readonly spaceId: string | null
    readonly generation: number
    onReset(listener: () => void): () => void
    authorize?: AttachmentAuthorize
}

export function createAttachmentGateway(
    session: AttachmentSession,
    options: {
        fetch: AttachmentFetch
        authorize?: AttachmentAuthorize
        timeoutMs?: number
    },
): AttachmentGateway {
    return {
        scope() {
            if (!session.origin || !session.person || !session.spaceId) return null
            return {
                origin: session.origin,
                userId: session.person.userId,
                email: session.person.email,
                spaceId: session.spaceId,
                generation: session.generation,
            }
        },
        onReset: (listener) => session.onReset(listener),
        authorize: (scope, method) => mint(session, options.authorize, scope, method),
        fetch: options.fetch,
        timeoutMs: options.timeoutMs,
    }
}

async function mint(
    session: AttachmentSession,
    fallback: AttachmentAuthorize | undefined,
    scope: AttachmentScope,
    method: string,
): Promise<AttachmentAuthorization | null> {
    const authorize = typeof session.authorize === 'function' ? session.authorize : fallback
    if (typeof authorize !== 'function') return null
    const auth = await authorize.call(session, scope, method)
    if (!auth) return null
    if (auth.credentials !== 'include' && auth.credentials !== 'omit') return null
    return {
        bearer: auth.bearer ?? null,
        cookie: auth.cookie ?? null,
        antiforgery: auth.antiforgery ?? null,
        credentials: auth.credentials,
    }
}
