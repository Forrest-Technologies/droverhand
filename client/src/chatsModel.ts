// Contract v1 GetChatsModel and SetChatsModel: the model of every chat of your own that has none of its own.
// Nothing chosen follows the bot defaults.

import { conversationChoices, conversationKey, type ModelChoice } from './modelChoice.ts'
import type { ConversationModelOption, UnavailableConversationConnection } from './conversationModel.ts'

export type NamedModel = { modelConnectionId: string; model: string; name: string; connectionName: string }

export type ChatsModel = {
    chosen: NamedModel | null
    byDefault: NamedModel | null
    /** What a chat without its own model uses now. Null until a model is connected. */
    current: NamedModel | null
}

export type OfferedModels = { models: ConversationModelOption[]; unavailable: UnavailableConversationConnection[] }

export const chatsModelTitle = 'Model for your chats'
export const sameAsDefaults = 'Same as Bot defaults'

export function readChatsModel(value: unknown): ChatsModel {
    const record = objectOf(value)
    return { chosen: named(record.chosen), byDefault: named(record.byDefault), current: named(record.current) }
}

/** What the setting offers. The first row goes back to the bot defaults and says what that means now. */
export function settingRows(state: ChatsModel, offered: OfferedModels, facts: ReadonlyMap<string, string[]>): ModelChoice[] {
    const [first, ...rest] = rowsOf(state.byDefault ?? state.current, offered, facts)
    if (!first) return rest
    const now = state.byDefault?.name ??
        (state.current ? `No default is set, so ${state.current.name} stays` : 'No default is set')
    return [{ ...first, name: sameAsDefaults, facts: [now, ...first.facts.slice(1)] }, ...rest]
}

/** What a new chat offers. The first row is what it uses when nobody chooses. */
export function newChatRows(current: NamedModel, offered: OfferedModels, facts: ReadonlyMap<string, string[]>): ModelChoice[] {
    return rowsOf(current, offered, facts)
}

export function offeredModel(offered: OfferedModels, key: string): ConversationModelOption | undefined {
    return offered.models.find(item => conversationKey(item.model, item.connectionId) === key)
}

function rowsOf(first: NamedModel | null, offered: OfferedModels, facts: ReadonlyMap<string, string[]>) {
    return conversationChoices({
        ...offered,
        botModel: first?.model ?? '',
        botModelName: first?.name ?? '',
        botModelConnectionId: first?.modelConnectionId,
    }, '', facts)
}

function named(value: unknown): NamedModel | null {
    if (value === null) return null
    const record = objectOf(value)
    const { modelConnectionId, model, name, connectionName } = record
    if (typeof modelConnectionId !== 'string' || typeof model !== 'string' || !modelConnectionId || !model ||
        typeof name !== 'string' || typeof connectionName !== 'string') throw unreadable()
    return { modelConnectionId, model, name: name || model, connectionName }
}

function objectOf(value: unknown): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable()
    return value as Record<string, unknown>
}

function unreadable() {
    return new Error('The model for your chats could not be read.')
}
