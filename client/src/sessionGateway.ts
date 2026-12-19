import type { AttachmentFetch, AttachmentGateway } from './attachmentHandlers.ts'
import type { Session } from './session.ts'
import { readSessionScope } from './sessionScope.ts'

/**
 * Session-bound attachment gateway. Credentials stay on the session; screens
 * never see a bearer, cookie, or antiforgery token.
 */
export function createAttachmentGateway(
    session: Session,
    host: { fetch: AttachmentFetch; timeoutMs?: number },
): AttachmentGateway {
    return {
        scope() {
            return readSessionScope(session)
        },
        onReset: (listener) => session.onReset(listener),
        authorize: (scope, method) => session.authorize(scope, method),
        fetch: host.fetch,
        timeoutMs: host.timeoutMs,
    }
}
