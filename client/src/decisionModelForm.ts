import { priceOf, type DecisionModel, type DecisionModelKind, type DecisionModelState } from './decisionModel.ts'

export function decisionDraft(provider: DecisionModelKind, saved: DecisionModel | null) {
    const current = saved?.kind === provider.kind ? saved : null
    return {
        provider,
        destination: current?.address ?? current?.accountId ?? '',
        model: current?.model ?? provider.defaultModel ?? '',
        price: String(saved?.inputPricePerMillion ?? ''),
    }
}

type Draft = ReturnType<typeof decisionDraft>

export function keepsKey({ provider, destination }: Draft, saved: DecisionModel | null) {
    return saved?.hasKey && saved.kind === provider.kind &&
        (saved.address ?? saved.accountId ?? '') === destination.trim()
}

export function decisionWrite(draft: Draft, saved: DecisionModel | null, key: string, rekey: boolean) {
    const apiKey = key.trim()
    const { provider, model, destination, price } = draft
    if (rekey) {
        if (saved?.kind !== provider.kind || !apiKey) return { problem: 'Enter a new key.' }
        return { action: 'rekeyDecisionModel', args: { apiKey } }
    }
    if (provider.addressRule !== 'fixed' && !destination.trim()) {
        return { problem: provider.addressRule === 'account' ? 'Enter the account ID.' : 'Enter the server address.' }
    }
    if (!model.trim()) return { problem: 'Enter the model ID.' }
    if (!apiKey && provider.keyRule === 'required' && !keepsKey(draft, saved)) {
        return { problem: 'Enter a key for this provider and destination.' }
    }
    try {
        return {
            action: 'setDecisionModel',
            args: {
                kind: provider.kind,
                model: model.trim(),
                address: provider.addressRule === 'address' ? destination.trim() : null,
                accountId: provider.addressRule === 'account' ? destination.trim() : null,
                inputPricePerMillion: priceOf(price),
                ...(apiKey && { apiKey }),
            },
        }
    } catch {
        return { problem: 'Enter a price from 0 to 1,000,000 or leave it blank.' }
    }
}

export function fastUseBlock(state: DecisionModelState) {
    if (!state.fastComputerUseAllowed) return 'This server does not allow fast computer use.'
    if (!state.connection || !state.kinds.some((kind) => kind.kind === state.connection?.kind)) {
        return 'Connect an available decision model first.'
    }
    if (state.connection.status !== 'ready') return 'The decision model must pass a connection test first.'
    return null
}
