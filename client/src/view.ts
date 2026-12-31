import { mergeExchanges } from './botExchanges.ts'
import { answerId, attachCards, isCard, isHandoff, outgoing, workTarget } from './richHistory.ts'
import { attachNotes, noteApproval, noteChange } from './chatNotes.ts'
import { attachSkillAnswers } from './skillProposals.ts'
import { screenStep } from './screenSteps.ts'
import { attachLookups, isLookup, readLookup } from './lookups.ts'
import { readConnectOffer } from './toolCatalog.ts'
import { readPageLink } from './pages.ts'
import { proposedConnection, readProposal } from './proposal.ts'
import { attachToolResults, type ToolCall } from './toolCalls.ts'
import { readCard, validId } from './agentCards.ts'
import { readCharacter } from './character.ts'
import type { Activity, Bot, History, Message, Person, Reaction, StoredFile, Thread } from './client.ts'
import {
    readOutreachCard,
    readRuleSuggestion,
    readRuleSuggestionNotice,
    type RuleSuggestionNotice,
} from './chatCards.ts'
import type { ReferenceMark } from './composerReferences.ts'
import type { RunEnvelope } from './sse.ts'
import type { WireSession } from './session.ts'
import type { Sheet } from './poses.ts'

/** The server's default page when the client does not ask for a larger one. */
export const messagePageLimit = 50

export type LiveRun = {
    status: string
    text: string
    messageId?: string
    reconnecting: boolean
    childCalls: Map<string, { run: string; tool: Activity['tools'][number] }>
    tools: Map<string, Activity['tools'][number]>
    ruleSuggestion?: RuleSuggestionNotice
    lastSeq: number
}

export function liveRun(): LiveRun {
    return { status: 'queued', text: '', reconnecting: false, tools: new Map(), childCalls: new Map(), lastSeq: 0 }
}

export function activityOf(live: LiveRun): Activity {
    const activity: Activity = {
        status: live.status,
        reconnecting: live.reconnecting,
        message: live.messageId,
        text: live.text,
        tools: [...live.tools.values()].map((tool) => ({ ...tool })),
    }
    if (live.ruleSuggestion) activity.ruleSuggestion = { ...live.ruleSuggestion }
    return activity
}

/** Applies one root-run event. A seq at or below the cursor changes nothing, so a replay after reconnect is safe. */
export function applyRunEvent(live: LiveRun, event: RunEnvelope, rootRunId: string): 'duplicate' | 'cursor' | 'view' {
    if (event.seq <= live.lastSeq) return 'duplicate'
    live.lastSeq = event.seq
    const child = event.runId !== rootRunId
    const helperId = child && event.type.startsWith('tool.') ? [...live.tools.values()].find(
        item => item.handoff?.target?.run === event.runId && item.handoff.outcome === 'running',
    )?.handoff?.target?.bot : undefined
    if (child && !helperId) return 'cursor'
    const data = payload(event)
    if (event.type === 'message.delta') {
        if (data.kind !== 'text' || typeof data.text !== 'string') return 'cursor'
        if (typeof data.messageId === 'string') {
            if (
                live.messageId &&
                live.messageId !== data.messageId &&
                live.text &&
                data.text &&
                !live.text.endsWith('\n\n')
            ) {
                live.text += live.text.endsWith('\n') ? '\n' : '\n\n'
            }
            live.messageId = data.messageId
        }
        live.text += data.text
        return 'view'
    }
    if (event.type === 'run.queued' || event.type === 'run.started' || event.type === 'run.waiting' || isRunEnd(event.type)) {
        if (typeof data.status === 'string') live.status = data.status
        return 'view'
    }
    if (event.type === 'rule.suggested') {
        const notice = readRuleSuggestionNotice(data)
        if (!notice) return 'cursor'
        live.ruleSuggestion = notice
        return 'view'
    }
    if (event.type === 'tool.requested') {
        if (typeof data.toolCallId !== 'string') return 'cursor'
        const tool = {
            state: 'requested',
            toolName: typeof data.toolName === 'string' ? data.toolName : '',
            title: typeof data.title === 'string' ? data.title : '',
            arguments: typeof data.arguments === 'string' ? data.arguments : undefined,
            toolCallId: data.toolCallId,
            effect: typeof data.effect === 'string' ? data.effect : '',
        }
        if (child) {
            // Only a question for the person crosses into the calling conversation.
            live.childCalls.set(tool.toolCallId, { run: event.runId, tool: { ...tool, helperId } })
            return 'cursor'
        }
        live.tools.set(tool.toolCallId, tool)
        return 'view'
    }
    const toolId = typeof data.toolCallId === 'string' ? data.toolCallId : ''
    if (child) {
        const pending = live.childCalls.get(toolId)
        if (!pending || pending.run !== event.runId) return 'cursor'
        if (event.type !== 'tool.approval_requested') {
            if (!['tool.approved', 'tool.denied', 'tool.completed'].includes(event.type)) return 'cursor'
            live.childCalls.delete(toolId)
            return live.tools.delete(toolId) ? 'view' : 'cursor'
        }
        if (live.tools.has(toolId)) return 'cursor'
        live.tools.set(toolId, pending.tool)
    }
    const tool = toolId ? live.tools.get(toolId) : undefined
    if (!tool) return 'cursor'
    if (event.type === 'tool.approval_requested') {
        tool.state = 'awaiting_approval'
        tool.approvalRequestedAt = event.createdAt
        if (data.aboutYou) tool.noteApproval = noteApproval(tool.toolName, data.aboutYou)
        if (!child && data.canApproveFor15Minutes === true) tool.canApproveFor15Minutes = true
        const consent = Array.isArray(data.details) && data.details.find(item => item?.name === 'consent')
        if (typeof consent?.text === 'string') tool.consent = consent.text
    } else if (event.type === 'tool.started') tool.state = 'running'
    else if (event.type === 'tool.approved') tool.state = 'approved'
    else if (event.type === 'tool.denied') tool.state = 'denied'
    else if (event.type === 'delegation.started' && isHandoff(tool.toolName)) {
        const target = workTarget(data.childRunId, data.childBotId, data.childThreadId)
        const work = outgoing(tool.arguments, undefined, 'running')
        if (!work || !target || (work.bot && work.bot !== target.bot)) return 'cursor'
        tool.handoff = { ...work, target }
        if (tool.toolName === 'delegate' || tool.toolName === 'message_bot')
            tool.handoff.started = { seq: event.seq, at: event.createdAt }
    } else if (event.type === 'delegation.completed' && tool.handoff?.target &&
        tool.handoff.target.run === data.childRunId && tool.handoff.target.bot === data.childBotId) {
        tool.handoff = { ...tool.handoff, outcome: data.outcome === 'completed' ? 'done' :
            data.outcome === 'cancelled' ? 'stopped' : 'failed',
            answer: typeof data.summary === 'string' ? data.summary : undefined }
        if (tool.handoff.started) tool.handoff.ended = { seq: event.seq, at: event.createdAt }
    } else if (event.type === 'tool.completed' && typeof data.outcome === 'string') {
        tool.state = data.outcome
        if (data.aboutYou && data.isError === false && tool.state === 'completed')
            tool.chatNote = noteChange(toolId, tool.toolName, data.aboutYou)
        if (isCard(tool.toolName) && validId(toolId) && tool.state === 'completed' && data.isError === false)
            tool.card = readCard(toolId, data.preview)
        if (isLookup(tool.toolName) && validId(toolId))
            tool.lookup = readLookup(toolId, tool.toolName, data.preview, tool.arguments)
        if ((tool.toolName === 'tools.suggest_connection' || tool.toolName === 'tools_suggest_connection')
            && validId(toolId) && tool.state === 'completed' && data.isError === false)
            tool.connectOffer = readConnectOffer(toolId, data.preview)
        if ((tool.toolName === 'tools.propose_connection' || tool.toolName === 'tools_propose_connection')
            && validId(toolId) && tool.state === 'completed' && data.isError === false)
            tool.proposedConnection = proposedConnection(data.preview)
    } else return 'cursor'
    return 'view'
}

export function projectPerson(session: WireSession): Person {
    return {
        userId: session.userId,
        sessionOnly: session.sessionOnly,
        account: session.email,
        displayName: session.displayName,
        spaces: session.spaces.map((space) => ({ id: space.id, name: space.name, role: space.role })),
    }
}

export function projectBots(value: unknown): Bot[] {
    if (!Array.isArray(value)) throw new Error('The server’s bots could not be read.')
    return value.map(projectBot)
}

export function projectThread(value: unknown): Thread {
    const record = recordOf(value, 'thread')
    const thread: Thread = {
        id: required(record, 'id', 'thread'),
        botId: required(record, 'botId', 'thread'),
        isMain: record.isMain === true,
        isShared: record.isShared === true,
        lastActivityAt: required(record, 'lastActivityAt', 'thread'),
    }
    if (record.isYours === true) thread.isYours = true
    if (typeof record.title === 'string') thread.title = record.title
    if (typeof record.activeRunId === 'string') thread.activeRunId = record.activeRunId
    if (typeof record.projectId === 'string') thread.projectId = record.projectId
    if (typeof record.contextFromPosition === 'number') thread.contextFromPosition = record.contextFromPosition
    if (record.attention && typeof record.attention === 'object') {
        const attention = record.attention as Record<string, unknown>
        thread.attention = {
            waitingForYou: attention.waitingForYou === true,
            hasNew: attention.hasNew === true,
            failed: attention.failed === true,
        }
    }
    return thread
}

export function projectMessage(value: unknown, userId: string): Message {
    const record = recordOf(value, 'message')
    const parts = Array.isArray(record.parts) ? record.parts : []
    const text: string[] = []
    const skills: ReferenceMark[] = []
    const files: StoredFile[] = []
    const tools: string[] = []
    const calls: ToolCall[] = []
    const links: { title: string; site: string; address: string }[] = []
    let quote: Message['quote']
    let pageQuote: Message['pageQuote']
    for (const part of parts) {
        if (!part || typeof part !== 'object') continue
        const item = part as Record<string, unknown>
        if (item.kind === 'text' && typeof item.text === 'string') text.push(item.text)
        if (item.kind === 'bot_mention') {
            const bot = item.botMention as { botId?: unknown; botName?: unknown } | null
            if (typeof bot?.botId === 'string' && typeof bot.botName === 'string') {
                skills.push({ kind: 'bot', id: bot.botId, name: bot.botName, start: text.join('').length })
                text.push('@' + bot.botName)
            }
        }
        if (item.kind === 'page_reference') {
            const page = item.pageReference as { pageId?: unknown; title?: unknown } | null
            if (typeof page?.pageId === 'string' && typeof page.title === 'string') {
                pageQuote = {
                    id: page.pageId,
                    title: page.title,
                    excerpt: typeof item.text === 'string' ? item.text : undefined,
                }
            }
        }
        if (item.kind === 'skill_reference') {
            const skill = item.skillReference as { skillId?: unknown; name?: unknown } | null
            if (typeof skill?.skillId === 'string' && typeof skill.name === 'string') {
                skills.push({ id: skill.skillId, name: skill.name, start: text.join('').length })
                text.push('@' + skill.name)
            }
        }
        if (item.kind === 'tool_call' && typeof item.toolName === 'string') {
            const label = toolLabel(item.toolName, item.arguments)
            tools.push(label)
            if (typeof item.toolCallId === 'string') {
                calls.push({
                    id: item.toolCallId,
                    name: item.toolName,
                    label,
                    ...(typeof item.arguments === 'string' && { arguments: item.arguments }),
                })
            }
        }
        if ((item.kind === 'file' || item.kind === 'image') && item.file && typeof item.file === 'object') {
            files.push(projectFile(item.file as Record<string, unknown>))
        }
        if (item.kind === 'source' && typeof item.url === 'string') {
            links.push({ title: typeof item.text === 'string' && item.text ? item.text : item.url, site: siteOf(item.url), address: item.url })
        }
        if (item.kind === 'quote' && typeof item.quotedMessageId === 'string') {
            quote = {
                id: item.quotedMessageId,
                author: typeof item.author === 'string' ? item.author : undefined,
                text: typeof item.text === 'string' ? item.text : undefined,
            }
        }
    }
    const createdAt = required(record, 'createdAt', 'message')
    const message: Message = {
        id: required(record, 'id', 'message'),
        role: required(record, 'role', 'message'),
        createdAt,
        text: text.join(''),
        files,
        pending: record.position == null,
        steers: record.steers === true,
        owned: !!userId && (
            (record.role === 'user' && record.authorUserId === userId) ||
            (record.role === 'assistant' && record.runPrincipalUserId === userId)
        ),
        tools,
        edited: record.edited === true,
        scheduled: typeof record.scheduleId === 'string',
    }
    if (message.role === 'user') {
        const answered = answerId(parts)
        if (answered) message.answerTo = answered
    }
    if (typeof record.runId === 'string') message.runId = record.runId
    if (typeof record.model === 'string') message.model = record.model
    if (typeof record.steerableRunId === 'string') message.steerableRunId = record.steerableRunId
    if (record.withheld === true) message.withheld = true
    if (calls.length) message.toolCalls = calls
    if (links.length) message.links = links
    if (quote) message.quote = quote
    if (pageQuote) message.pageQuote = pageQuote
    if (skills.length) message.skills = skills
    if (Array.isArray(record.versions)) message.versions = record.versions.filter((item): item is string => typeof item === 'string')
    if (Array.isArray(record.reactions)) message.reactions = record.reactions.filter(isReaction).map(projectReaction)
    if (record.outreach != null) message.outreach = readOutreachCard(record.outreach)
    if (record.suggestion != null) {
        const suggestion = readRuleSuggestion(record.suggestion)
        if (suggestion.messageId.toLowerCase() !== message.id.toLowerCase()) {
            throw new Error('The server’s message could not be read.')
        }
        message.suggestion = suggestion
    }
    return message
}

// A skill the bot read is named, as the live run names it, and a step on a screen is said in words.
// Every other tool keeps its own name.
function toolLabel(name: string, given: unknown) {
    if (name !== 'skill_load') return screenStep(name, given) ?? name
    try {
        const skill = JSON.parse(String(given))?.name
        if (typeof skill === 'string') return `Read the skill "${skill.trim().replace(/^@/, '')}"`
    } catch {}
    return 'Read a skill'
}

export function projectHistory(thread: Thread, page: unknown, userId: string): History {
    const record = recordOf(page, 'history')
    if (!Array.isArray(record.messages)) throw new Error('The server’s history could not be read.')
    const history: History = {
        summary: thread,
        pageSize: messagePageLimit,
        hasEarlier: record.hasEarlier === true,
        messages: record.messages.map((item) => projectMessage(item, userId)),
    }
    attachCards(thread, history.messages, record.messages)
    attachPages(history.messages, record.messages)
    attachSkillAnswers(history.messages, record.messages)
    attachLookups(history.messages, record.messages)
    if (thread.isYours) attachNotes(history.messages, record.messages)
    attachConnectOffers(history.messages, record.messages)
    attachProposals(history.messages, record.messages)
    attachToolResults(history.messages, record.messages)
    history.messages = mergeExchanges(thread, history.messages, record.messages, record.exchanges)
    if (typeof record.next === 'string' && record.next) history.next = record.next
    return history
}

function attachPages(messages: Message[], raw: unknown[]) {
    const answers = new Map<string, unknown>()
    raw.forEach((row, index) => {
        const message = messages[index]
        if (message.withheld || message.role !== 'tool') return
        const parts = Array.isArray((row as { parts?: unknown }).parts) ? (row as { parts: unknown[] }).parts : []
        for (const part of parts) {
            const item = part && typeof part === 'object' ? part as Record<string, unknown> : {}
            if (item.kind === 'tool_result' && typeof item.toolCallId === 'string') answers.set(item.toolCallId, item.result)
        }
    })
    raw.forEach((row, index) => {
        const message = messages[index]
        if (message.withheld || message.role !== 'assistant') return
        const parts = Array.isArray((row as { parts?: unknown }).parts) ? (row as { parts: unknown[] }).parts : []
        for (const part of parts) {
            const item = part && typeof part === 'object' ? part as Record<string, unknown> : {}
            if (item.kind !== 'tool_call' || typeof item.toolCallId !== 'string') continue
            const name = typeof item.toolName === 'string' ? item.toolName : ''
            if (name !== 'output.write' && name !== 'output_write') continue
            const link = readPageLink(answers.get(item.toolCallId))
            if (!link) continue
            message.pages = [...message.pages ?? [], link]
        }
    })
}

function attachConnectOffers(messages: Message[], raw: unknown[]) {
    const answers = new Map<string, unknown>()
    raw.forEach((row, index) => {
        const message = messages[index]
        if (message.withheld || message.role !== 'tool') return
        const parts = Array.isArray((row as { parts?: unknown }).parts) ? (row as { parts: unknown[] }).parts : []
        for (const part of parts) {
            const item = part && typeof part === 'object' ? part as Record<string, unknown> : {}
            if (item.kind === 'tool_result' && typeof item.toolCallId === 'string') answers.set(item.toolCallId, item.result)
        }
    })
    raw.forEach((row, index) => {
        const message = messages[index]
        if (message.withheld || message.role !== 'assistant') return
        const parts = Array.isArray((row as { parts?: unknown }).parts) ? (row as { parts: unknown[] }).parts : []
        for (const part of parts) {
            const item = part && typeof part === 'object' ? part as Record<string, unknown> : {}
            if (item.kind !== 'tool_call' || typeof item.toolCallId !== 'string') continue
            const name = typeof item.toolName === 'string' ? item.toolName : ''
            if (name !== 'tools.suggest_connection' && name !== 'tools_suggest_connection') continue
            const offer = readConnectOffer(item.toolCallId, answers.get(item.toolCallId))
            if (!offer) continue
            message.connectOffers = [...message.connectOffers ?? [], offer]
        }
    })
}

function attachProposals(messages: Message[], raw: unknown[]) {
    const answers = new Map<string, unknown>()
    raw.forEach((row, index) => {
        const message = messages[index]
        if (message.withheld || message.role !== 'tool') return
        const parts = Array.isArray((row as { parts?: unknown }).parts) ? (row as { parts: unknown[] }).parts : []
        for (const part of parts) {
            const item = part && typeof part === 'object' ? part as Record<string, unknown> : {}
            if (item.kind === 'tool_result' && typeof item.toolCallId === 'string') answers.set(item.toolCallId, item.result)
        }
    })
    raw.forEach((row, index) => {
        const message = messages[index]
        if (message.withheld || message.role !== 'assistant') return
        const parts = Array.isArray((row as { parts?: unknown }).parts) ? (row as { parts: unknown[] }).parts : []
        for (const part of parts) {
            const item = part && typeof part === 'object' ? part as Record<string, unknown> : {}
            if (item.kind !== 'tool_call' || typeof item.toolCallId !== 'string') continue
            const name = typeof item.toolName === 'string' ? item.toolName : ''
            if (name !== 'tools.propose_connection' && name !== 'tools_propose_connection') continue
            const proposal = readProposal(item.arguments)
            if (!proposal) continue
            message.proposals = [...message.proposals ?? [], {
                toolCallId: item.toolCallId,
                proposal,
                connection: proposedConnection(answers.get(item.toolCallId)),
            }]
        }
    })
}

export function projectThreads(value: unknown): Thread[] {
    if (!Array.isArray(value)) throw new Error('The server’s threads could not be read.')
    return value.map(projectThread)
}

export type AccountAppearance = {
    themeId: string
    mode: 'system' | 'dark' | 'light' | 'black'
    accent: string
    liveness: string
}

const appearanceModes = ['system', 'dark', 'light', 'black'] as const
const appearanceAccents = new Set(['theme', 'orange', 'green', 'blue'])
const appearanceLiveness = new Set(['trail-ticker', 'ticker', 'edge-ticker', 'trail', 'edge', 'all'])
const themeIdPattern = /^[a-z]+(-[a-z]+)*$/

export function projectAppearance(value: unknown): AccountAppearance {
    const record = recordOf(value, 'appearance')
    const themeId = required(record, 'themeId', 'appearance')
    const mode = required(record, 'mode', 'appearance')
    const accent = required(record, 'accent', 'appearance')
    const liveness = required(record, 'liveness', 'appearance')
    if (!isAppearance(themeId, mode, accent, liveness)) throw new Error('The server’s appearance could not be read.')
    return { themeId, mode, accent, liveness }
}

/** The four fields the account appearance route accepts. Anything else stays off the wire. */
export function appearanceBody(value: AccountAppearance): AccountAppearance {
    if (typeof value.themeId !== 'string' || value.themeId.length > 40 || !themeIdPattern.test(value.themeId)) {
        throw new Error('Use a lowercase hyphenated theme id.')
    }
    if (!(appearanceModes as readonly string[]).includes(value.mode)) throw new Error('Choose a supported mode.')
    if (typeof value.accent !== 'string' || value.accent.length > 40 || !appearanceAccents.has(value.accent)) {
        throw new Error('Choose a supported accent.')
    }
    if (typeof value.liveness !== 'string' || value.liveness.length > 20 || !appearanceLiveness.has(value.liveness)) {
        throw new Error('Choose a supported liveness.')
    }
    return { themeId: value.themeId, mode: value.mode, accent: value.accent, liveness: value.liveness }
}

export type SpaceThemeFile = { id: string; name: string; source: string; file: string }

export function projectSpaceThemes(value: unknown): SpaceThemeFile[] {
    if (!Array.isArray(value)) throw new Error('The server’s themes could not be read.')
    return value.map((item) => {
        const record = recordOf(item, 'theme')
        return {
            id: required(record, 'id', 'theme'),
            name: required(record, 'name', 'theme'),
            source: required(record, 'source', 'theme'),
            file: required(record, 'file', 'theme'),
        }
    })
}

function isAppearance(themeId: string, mode: string, accent: string, liveness: string): mode is AccountAppearance['mode'] {
    return (
        themeId.length <= 40 &&
        themeIdPattern.test(themeId) &&
        (appearanceModes as readonly string[]).includes(mode) &&
        appearanceAccents.has(accent) &&
        accent.length <= 40 &&
        appearanceLiveness.has(liveness) &&
        liveness.length <= 20
    )
}

function projectBot(value: unknown): Bot {
    const record = recordOf(value, 'bot')
    const avatar = record.avatar && typeof record.avatar === 'object' ? (record.avatar as Record<string, unknown>) : {}
    const bot: Bot = {
        id: required(record, 'id', 'bot'),
        name: required(record, 'name', 'bot'),
        handle: required(record, 'handle', 'bot'),
        status: required(record, 'status', 'bot'),
        model: required(record, 'model', 'bot'),
    }
    if (typeof record.pinnedAt === 'string' && Number.isFinite(Date.parse(record.pinnedAt))) bot.pinnedAt = record.pinnedAt
    if (typeof record.descriptionForBots === 'string' && record.descriptionForBots) bot.purpose = record.descriptionForBots
    if (typeof record.parentBotId === 'string') bot.parentBotId = record.parentBotId
    const character = readCharacter(avatar.character)
    if (character) bot.character = character
    if (typeof avatar.emoji === 'string') bot.emoji = avatar.emoji
    if (typeof avatar.fileId === 'string') bot.fileId = avatar.fileId
    if (typeof avatar.sheetFileId === 'string') bot.sheetFileId = avatar.sheetFileId
    if (avatar.liveFace === true) bot.liveFace = true
    const sheet = sheetOf(avatar.sheet)
    if (sheet) bot.sheet = sheet
    return bot
}

function projectFile(record: Record<string, unknown>): StoredFile {
    const file: StoredFile = {
        id: required(record, 'id', 'file'),
        name: required(record, 'name', 'file'),
        size: typeof record.size === 'number' ? record.size : 0,
        contentType: typeof record.contentType === 'string' ? record.contentType : '',
        kind: typeof record.kind === 'string' ? record.kind : '',
    }
    if (typeof record.width === 'number') file.width = record.width
    if (typeof record.height === 'number') file.height = record.height
    if (typeof record.caption === 'string') file.caption = record.caption
    return file
}

function projectReaction(record: Record<string, unknown>): Reaction {
    return {
        key: required(record, 'key', 'reaction'),
        count: typeof record.count === 'number' ? record.count : 0,
        mine: record.mine === true,
    }
}

function isReaction(value: unknown): value is Record<string, unknown> {
    return !!value && typeof value === 'object' && typeof (value as { key?: unknown }).key === 'string'
}

function sheetOf(value: unknown): Sheet | undefined {
    if (!value || typeof value !== 'object') return undefined
    const record = value as Record<string, unknown>
    if (typeof record.frameWidth !== 'number' || typeof record.frameHeight !== 'number' || !record.states || typeof record.states !== 'object') {
        return undefined
    }
    return record as Sheet
}

function siteOf(address: string): string {
    try {
        return new URL(address).host
    } catch {
        return address
    }
}

function payload(event: RunEnvelope): Record<string, unknown> {
    try {
        const value = JSON.parse(event.data) as unknown
        return value && typeof value === 'object' ? (value as Record<string, unknown>) : {}
    } catch {
        return {}
    }
}

function isRunEnd(type: string): boolean {
    return type === 'run.completed' || type === 'run.failed' || type === 'run.cancelled'
}

function recordOf(value: unknown, label: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error(`The server’s ${label} could not be read.`)
    return value as Record<string, unknown>
}

function required(record: Record<string, unknown>, name: string, label: string): string {
    const value = record[name]
    if (typeof value !== 'string' || !value) throw new Error(`The server’s ${label} could not be read.`)
    return value
}
