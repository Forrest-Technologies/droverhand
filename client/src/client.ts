import type { OutreachCard, RuleSuggestion, RuleSuggestionNotice } from './chatCards.ts'

export type {
    OutreachApproval,
    OutreachApprovalState,
    OutreachCard,
    OutreachFeedback,
    OutreachKind,
    OutreachState,
    RuleSuggestion,
    RuleSuggestionAnswer,
    RuleSuggestionClosedReason,
    RuleSuggestionNotice,
    RuleSuggestionStatus,
} from './chatCards.ts'

export type Space = { id: string; name: string; role: string }
/** A closed server has no first account to create, so it asks for no code. */
export type SetupStatus = { open: boolean; requiresCode: boolean }
export type Person = { userId?: string; sessionOnly: boolean; account: string; displayName: string; spaces: Space[] }
export type Bot = {
    pinnedAt?: string
    id: string
    name: string
    handle: string
    status: string
    model: string
    purpose?: string
    character?: import('./character.ts').Character
    emoji?: string
    parentBotId?: string
    fileId?: string
    sheetFileId?: string
    sheet?: import('./poses').Sheet
    liveFace?: boolean
}
export type Thread = {
    /** One inbox read after an authenticated notification tap. */
    notificationTarget?: boolean
    id: string
    contextFromPosition?: number | null
    title?: string
    botId: string
    isMain: boolean
    isYours?: boolean
    isShared: boolean
    activeRunId?: string
    projectId?: string
    attention?: { waitingForYou: boolean; hasNew: boolean; failed: boolean }
    lastActivityAt: string
}
export type Reaction = { key: string; count: number; mine: boolean }
export type StoredFile = {
    id: string
    name: string
    size: number
    contentType: string
    kind: string
    width?: number
    height?: number
    caption?: string
}
export type Message = {
    id: string
    blocks?: import('./Reply').ReplyBlock[]
    reactions?: Reaction[]
    role: string
    createdAt: string
    links?: import('./ReplyLinks').ReplyLink[]
    excerpt?: string
    quote?: { id: string; author?: string; text?: string }
    /** Where the text names a bot or skill the person chose with @. */
    skills?: import('./composerReferences').ReferenceMark[]
    runId?: string
    text: string
    files: StoredFile[]
    pending: boolean
    steers: boolean
    owned: boolean
    versions?: string[]
    steerableRunId?: string
    withheld?: boolean
    scheduled: boolean
    model?: string
    tools: string[]
    /** The calls behind `tools`, with their arguments and results, when the server sent them. */
    toolCalls?: import('./toolCalls').ToolCall[]
    pages?: { id: string; title: string }[]
    pageQuote?: { id: string; title: string; excerpt?: string }
    edited: boolean
    cards?: import('./agentCards').AgentCard[]
    skillAnswers?: import('./skillProposals').SkillAnswer[]
    lookups?: import('./lookups').Lookup[]
    chatNotes?: import('./chatNotes').ChatNote[]
    connectOffers?: import('./toolCatalog').ConnectOffer[]
    proposals?: { toolCallId: string; proposal: import('./proposal').Proposal; connection?: string }[]
    answerTo?: string
    handoffs?: import('./richHistory').Handoff[]
    outreach?: OutreachCard
    suggestion?: RuleSuggestion
}
export type History = {
    summary: Thread
    pageSize: number
    next?: string
    hasEarlier: boolean
    messages: Message[]
}
export type Project = {
    showProjectBoards?: boolean
    boardsAllowed?: boolean
    boardEnabled?: boolean | null
    hasBoardHistory?: boolean
    closedAt?: string | null
    status?: string | null
    id: string
    botIds?: string[]
    name: string
    description: string
    instructions: string
    /** Its bots see the pages of this knowledge base first. Left out by a server that has no knowledge bases. */
    knowledgeBaseId?: string | null
}
export type Connection = {
    id: string
    name: string
    kind: string
    status: string
    defaultModel?: string
    lastCheckedAt?: string
    hasKey: boolean
    signInStatus?: string
}
export type Activity = {
    status: string
    reconnecting: boolean
    message?: string
    text: string
    tools: {
        state: string
        toolName: string
        title: string
        arguments?: string
        toolCallId: string
        effect: string
        handoff?: import('./richHistory').Handoff
        card?: import('./agentCards').AgentCard
        lookup?: import('./lookups').Lookup
        connectOffer?: import('./toolCatalog').ConnectOffer
        proposedConnection?: string
        approvalRequestedAt?: string
        helperId?: string
        noteApproval?: import('./chatNotes').NoteApproval
        chatNote?: import('./chatNotes').ChatNote
        canApproveFor15Minutes?: boolean
        consent?: string
    }[]
    ruleSuggestion?: RuleSuggestionNotice
}
export type Signal = {
    kind: string
    sent?: number
    total?: number
    threadId?: string
    runId?: string
    messageId?: string
}
let subscription = 0
export function nextSubscription() {
    return ++subscription
}
export type Params = Record<string, unknown>
export type Request = {
    <T>(action: string, args?: Params, onEvent?: (a: Activity | Signal) => void): Promise<T>
    sharing?: import('./fileSharing').FileSharing
    speech?: import('./speechControls').SpeechControls
}
export type Scope = { account: string; space: string }

let transport: Request | undefined

// One transport per host. Session and space changes belong inside that transport.
export function configureTransport(request: Request) {
    if (transport) throw new Error('Transport already configured')
    transport = request
}

export function fileSharing() {
    return transport?.sharing
}

export function speechControls() {
    return transport?.speech
}

export const call: Request = <T>(action: string, args?: Params, onEvent?: (event: Activity | Signal) => void) => {
    if (!transport) return Promise.reject(new Error('Missing client transport'))
    return transport<T>(action, args, onEvent)
}
export const label = (t: Thread) => (t.isMain ? 'Main chat' : t.title || (t.isYours ? 'New chat' : 'Side chat'))
export function failure(ex: unknown) {
    return ex instanceof Error ? ex.message : 'Couldn’t connect. Try again.'
}
