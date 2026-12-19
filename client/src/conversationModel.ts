// Contract v1 conversation model override: GetConversationModelsAcrossConnections and
// ChooseConversationModelAcrossConnections. The Chat and Options screens already read this
// Choice shape. Null model, effort and web search go back to the bot. An empty effort is the
// model's own default.

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'
const webSearchValues = new Set(['off', 'automatic', 'on'])

export class ConversationModelProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'ConversationModelProblem'
    }
}

export type ConversationModelOption = {
    name: string
    model: string
    provider?: string
    kindName?: string
    connectionId?: string
    reasoningEfforts?: string[]
    webSearch: boolean
}

export type UnavailableConversationConnection = {
    name: string
    problem: string
    connectionId: string
}

export type ConversationChoice = {
    chosen?: string
    chosenConnectionId?: string
    botModel: string
    botModelName: string
    botModelConnectionId?: string
    reasoningEffort?: string
    webSearch?: string
    models: ConversationModelOption[]
    unavailable: UnavailableConversationConnection[]
}

export type ChooseModelBody = {
    model: string | null
    connectionId: string | null
    reasoningEffort: string | null
    webSearch: string | null
}

export function threadIdOf(args: Record<string, unknown>): string {
    const value = args.thread
    if (typeof value !== 'string' || !isUuid(value)) throw new ConversationModelProblem('Choose a conversation first.')
    return value
}

export function chooseBodyOf(args: Record<string, unknown>): ChooseModelBody {
    return {
        model: optionalModel(args.model),
        connectionId: optionalConnection(args.connection),
        reasoningEffort: optionalEffort(args.effort),
        webSearch: optionalSearch(args.search),
    }
}

export function readChoice(value: unknown): ConversationChoice {
    const record = objectOf(value, 'The server’s models could not be read.')
    if (!Array.isArray(record.models)) throw new ConversationModelProblem('The server’s models could not be read.')
    const choice: ConversationChoice = {
        botModel: textOf(record, 'botModel'),
        botModelName: textOf(record, 'botModelName'),
        models: record.models.map(readOption),
        unavailable: Array.isArray(record.unavailable) ? record.unavailable.map(readUnavailable) : [],
    }
    const chosen = optionalText(record.chosen)
    if (chosen) choice.chosen = chosen
    const chosenConnectionId = optionalUuid(record.chosenConnectionId)
    if (chosenConnectionId) choice.chosenConnectionId = chosenConnectionId
    const botModelConnectionId = optionalUuid(record.botModelConnectionId)
    if (botModelConnectionId) choice.botModelConnectionId = botModelConnectionId
    if (typeof record.reasoningEffort === 'string') choice.reasoningEffort = record.reasoningEffort
    if (typeof record.webSearch === 'string') choice.webSearch = record.webSearch
    return choice
}

function readOption(value: unknown): ConversationModelOption {
    const record = objectOf(value, 'The server’s models could not be read.')
    const option: ConversationModelOption = {
        name: textOf(record, 'name'),
        model: textOf(record, 'model'),
        webSearch: record.webSearch === true,
    }
    const provider = optionalText(record.provider)
    if (provider) option.provider = provider
    const kindName = optionalText(record.kindName)
    if (kindName) option.kindName = kindName
    const connectionId = optionalUuid(record.connectionId)
    if (connectionId) option.connectionId = connectionId
    if (Array.isArray(record.reasoningEfforts)) {
        option.reasoningEfforts = record.reasoningEfforts.filter((item): item is string => typeof item === 'string' && !!item)
    }
    return option
}

function readUnavailable(value: unknown): UnavailableConversationConnection {
    const record = objectOf(value, 'The server’s models could not be read.')
    const connectionId = record.connectionId
    if (typeof connectionId !== 'string' || !connectionId) {
        throw new ConversationModelProblem('The server’s models could not be read.')
    }
    return {
        name: textOf(record, 'name'),
        problem: textOf(record, 'problem'),
        connectionId,
    }
}

function optionalModel(value: unknown): string | null {
    if (value == null || value === '') return null
    if (typeof value !== 'string' || !value.trim()) throw new ConversationModelProblem('Choose a model for this chat.')
    return value.trim()
}

function optionalConnection(value: unknown): string | null {
    if (value == null || value === '') return null
    if (typeof value !== 'string' || !isUuid(value)) throw new ConversationModelProblem('Choose a model connection of this space.')
    return value
}

function optionalEffort(value: unknown): string | null {
    if (value == null) return null
    if (typeof value !== 'string') throw new ConversationModelProblem('Choose a reasoning effort for this chat.')
    return value
}

function optionalSearch(value: unknown): string | null {
    if (value == null) return null
    if (typeof value !== 'string' || (value !== '' && !webSearchValues.has(value))) {
        throw new ConversationModelProblem('Choose web search for this chat.')
    }
    return value === '' ? null : value
}

function optionalText(value: unknown): string | undefined {
    return typeof value === 'string' && value ? value : undefined
}

function optionalUuid(value: unknown): string | undefined {
    return typeof value === 'string' && isUuid(value) ? value : undefined
}

function textOf(record: Record<string, unknown>, name: string): string {
    const value = record[name]
    if (typeof value !== 'string' || !value) throw new ConversationModelProblem('The server’s models could not be read.')
    return value
}

function objectOf(value: unknown, problem: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new ConversationModelProblem(problem)
    return value as Record<string, unknown>
}

function isUuid(value: string): boolean {
    return uuidPattern.test(value) && value !== emptyId
}
