import type { ModelInfo } from './catalog.ts'
import type { Request } from './client.ts'
import { conversationKey } from './modelChoice.ts'

/** What each connection's catalog says about its models. A list is whole without it, so a failure leaves only names. */
export async function factsOf(request: Request, connections: (string | undefined)[]) {
    const facts = new Map<string, string[]>()
    await Promise.allSettled([...new Set(connections)].map(async connection => {
        if (!connection) return
        for (const { model, facts: known } of await request<ModelInfo[]>('catalog', { connection }))
            if (known) facts.set(conversationKey(model, connection), known)
    }))
    return facts
}
