import { readApprovals } from './botEditor.ts'
import type { Definition } from './crewTree.ts'
import { readServerAddress } from './serverAddress.ts'
import { builtinThemes, defaultThemeId } from './palette.ts'
import day from '../assets/daybreak.json' with { type: 'json' }
import type {
    Activity,
    Bot,
    Connection,
    History,
    Message,
    Params,
    Person,
    Project,
    Reaction,
    Request,
    Signal,
    Space,
    StoredFile,
    Thread,
} from './client'
import type { Attachment } from './parts'
import type { RecentSearch } from './recentSearchHandlers'
import type { SearchHit, SearchResults } from './search'
import type { Appearance, Choice, Colors } from './theme'
import { defaults as DEFAULT_TYPING, type ChatPreferences } from './typing.ts'

export type FixtureSecureStorage = {
    status: () => Promise<{ available: boolean; sessionOnly: boolean }>
    get: (key: string) => Promise<string | null>
    set: (key: string, value: string) => Promise<void>
    remove: (key: string) => Promise<void>
    clearPrefix: (prefix: string) => Promise<void>
}

export type FixturePickedFile = {
    id: string
    name: string
    size: number
    contentType: string
    kind: string
    width?: number
    height?: number
    previewDataUri?: string
    previewText?: string
    previewCut?: boolean
    /** Small picture of a pasted image, made by the host. */
    thumbnail?: string
    problem?: string
}

export type FixturePickOptions = {
    mimeTypes: string[]
    maxBytes?: number
    purpose: 'attachment' | 'portrait' | 'project'
}

export type AndroidFixtureHost = {
    secureStorage: FixtureSecureStorage
    pickFile: (options: FixturePickOptions) => Promise<FixturePickedFile | null>
    /** Takes a picture pasted into the composer by its one-use ticket. */
    takePaste?: (ticket: number) => Promise<FixturePickedFile | null>
    now?: () => number
    stepDelayMs?: number
}

type StoredPreview = string | { text: string; cut: boolean } | null

type SpaceFixture = {
    bots: Bot[]
    threads: Thread[]
    messages: Map<string, Message[]>
    recentSearches: RecentSearch[]
    deleted: Map<string, { threadId: string; message: Message }>
    projects: Project[]
    projectFiles: Map<string, { id: string; name: string; size: number; contentType: string; kind: string; uploadedAt: string }[]>
    connections: Connection[]
    toolGrants: Map<string, { toolId: string; title: string; name: string; grant: string; description: string; ceiling: string; source: string; sensitivity: string; state: string; needsReview: boolean; alwaysAsks: boolean }[]>
    notes: Map<string, { id: string; text: string; origin: string; updatedAt: string }[]>
    instructions: { text: string; blocks: { id: string; name: string; text: string; enabled: boolean }[] }
    approvals: { level: string; locked: boolean; available: string[] }
    files: Map<string, StoredPreview>
}

type ActiveRun = {
    id: string
    threadId: string
    spaceId: string
    prompt: string
    awaitingApproval?: { toolCallId: string; toolName: string; title: string; arguments: string; effect: string }
    status: 'running' | 'completed' | 'cancelled' | 'failed'
    timers: ReturnType<typeof setTimeout>[]
    watchers: Map<number, { emit: (event: Activity | Signal) => void; resolve: (end: { status: string; reason?: string }) => void }>
}

const DEFAULT_ORIGIN = 'https://sample.droverhand.local'
const ADDRESS_KEY = 'drover:android:active-origin'
const SESSION_KEY_PREFIX = 'drover:android:session:'
const SCOPE_KEY_PREFIX = 'drover:android:scope:'

const SAMPLE_SPACES: Space[] = [
    { id: 'sample-space-ops', name: 'Sample Field Ops', role: 'owner' },
    { id: 'sample-space-staging', name: 'Sample Staging', role: 'member' },
]

function encodeKeyPart(value: string) {
    return encodeURIComponent(value.trim())
}

function normalizeOrigin(raw: string): string {
    const trimmed = raw.trim().replace(/\/+$/, '')
    if (!trimmed) return ''
    if (!/^https:\/\//i.test(trimmed)) {
        throw new Error('Server address must use HTTPS.')
    }
    return trimmed
}

function makePalette(light: boolean, black = false): Colors {
    const c = day[light ? 'light' : 'dark'].color
    return {
        light,
        base: black ? '#000000' : c['bg-0'],
        panel: black ? '#0B0E14' : c['bg-1'],
        card: black ? '#121722' : c['bg-2'],
        over: c['bg-3'],
        line: c.line,
        ink: c.text,
        sub: c['text-2'],
        intent: c.ember,
        on: c['on-accent'],
        live: c.ion,
        error: c.danger,
        mine: c['bg-3'],
        edge: c['text-2'],
    }
}

function buildThemes(): Choice[] {
    const dayDark = makePalette(false, false)
    const dayLight = makePalette(true, false)
    const dayBlack = makePalette(false, true)
    return [
        {
            id: 'daybreak',
            name: 'Daybreak (Sample)',
            variants: [
                { id: 'theme', name: 'Theme default', light: dayLight, dark: dayDark, black: dayBlack },
            ],
        },
    ]
}

function createSpaceFixture(spaceId: string, baseTime: number): SpaceFixture {
    const isOps = spaceId === 'sample-space-ops'
    const iso = (minutesAgo: number) => new Date(baseTime - minutesAgo * 60_000).toISOString()
    const dispatcherId = isOps ? 'sample-bot-dispatcher' : 'sample-bot-staging-helper'
    const scoutId = isOps ? 'sample-bot-scout' : 'sample-bot-staging-checker'
    const archivedId = 'sample-bot-paused'

    const bots: Bot[] = isOps
        ? [
              {
                  id: dispatcherId,
                  name: 'Sample Dispatcher',
                  handle: 'sample-dispatcher',
                  status: 'active',
                  model: 'sample/reasoning-v1',
                  purpose: 'Sample coordinator bot for Android host checks',
              },
              {
                  id: scoutId,
                  name: 'Sample Research Scout',
                  handle: 'sample-scout',
                  status: 'active',
                  model: 'sample/fast-v1',
                  purpose: 'Sample child bot demonstrating tree hierarchy',
                  parentBotId: dispatcherId,
              },
              {
                  id: archivedId,
                  name: 'Sample Paused Archivist',
                  handle: 'sample-archivist',
                  status: 'paused',
                  model: 'sample/fast-v1',
                  purpose: 'Sample paused bot to verify read-only drafting state',
                  parentBotId: dispatcherId,
              },
          ]
        : [
              {
                  id: dispatcherId,
                  name: 'Sample Staging Guide',
                  handle: 'sample-staging-guide',
                  status: 'active',
                  model: 'sample/fast-v1',
                  purpose: 'Sample bot in the second space to verify tenant isolation',
              },
              {
                  id: scoutId,
                  name: 'Sample QA Checker',
                  handle: 'sample-qa-checker',
                  status: 'active',
                  model: 'sample/reasoning-v1',
                  purpose: 'Sample verifier in staging',
                  parentBotId: dispatcherId,
              },
          ]

    const mainThreadId = isOps ? 'sample-thread-main' : 'sample-thread-staging-main'
    const sideThreadId = isOps ? 'sample-thread-side' : 'sample-thread-staging-side'
    const projectId = isOps ? 'sample-project-android' : 'sample-project-staging'
    const sampleFileId = isOps ? 'sample-file-notes' : 'sample-file-staging-notes'

    const sampleFile: StoredFile = {
        id: sampleFileId,
        name: isOps ? 'sample-android-checklist.txt' : 'sample-staging-notes.txt',
        size: 196,
        contentType: 'text/plain',
        kind: 'text',
    }

    const threads: Thread[] = [
        {
            id: mainThreadId,
            title: isOps ? 'Main chat' : 'Main chat',
            botId: dispatcherId,
            isMain: true,
            isShared: false,
            lastActivityAt: iso(4),
            attention: { waitingForYou: false, hasNew: false, failed: false },
        },
        {
            id: sideThreadId,
            title: isOps ? 'Sample Foldable & IME Check' : 'Sample Staging Verification',
            botId: scoutId,
            isMain: false,
            isShared: false,
            projectId,
            lastActivityAt: iso(18),
            attention: { waitingForYou: false, hasNew: false, failed: false },
        },
    ]

    const mainMessages: Message[] = [
        {
            id: `${mainThreadId}-m1`,
            role: 'user',
            createdAt: iso(25),
            text: 'Sample check: verify Android shared React screens, insets, keyboard, and file preview.',
            files: [sampleFile],
            pending: false,
            steers: false,
            owned: true,
            scheduled: false,
            tools: [],
            edited: false,
        },
        {
            id: `${mainThreadId}-m2`,
            role: 'assistant',
            createdAt: iso(24),
            text:
                'Sample fixture reply from ' +
                (isOps ? 'Sample Dispatcher' : 'Sample Staging Guide') +
                '.\n\nSend any message to stream a deterministic sample response, or include the word "approve" to inspect a sample tool approval prompt.',
            files: [],
            pending: false,
            steers: false,
            owned: false,
            scheduled: false,
            model: 'sample/reasoning-v1',
            tools: ['sample.inspect_layout'],
            edited: false,
            reactions: [{ key: 'good', count: 1, mine: false }],
            links: [
                {
                    title: 'Sample HTTPS reference',
                    site: 'example.com',
                    address: 'https://example.com/droverhand-sample',
                },
            ],
        },
    ]

    const sideMessages: Message[] = [
        {
            id: `${sideThreadId}-m1`,
            role: 'assistant',
            createdAt: iso(18),
            text: 'Sample side chat ready. Unfold the window past 800dp to verify the navigation rail and split layout.',
            files: [],
            pending: false,
            steers: false,
            owned: false,
            scheduled: false,
            model: 'sample/fast-v1',
            tools: [],
            edited: false,
        },
    ]

    const messages = new Map<string, Message[]>([
        [mainThreadId, mainMessages],
        [sideThreadId, sideMessages],
    ])

    const files = new Map<string, StoredPreview>([
        [
            sampleFileId,
            {
                text:
                    'Sample fixture attachment (not live server data)\n' +
                    '- Narrow & unfolded layouts (>= 800dp rail)\n' +
                    '- Safe area insets & IME resize\n' +
                    '- Hardware keyboard Ctrl/Meta+Enter send\n' +
                    '- Android Back navigation & SAF picker',
                cut: false,
            },
        ],
    ])

    const projects: Project[] = [
        {
            id: projectId,
            botIds: [dispatcherId, scoutId],
            name: isOps ? 'Sample Android Rollout' : 'Sample Staging Project',
            description: 'Sample project fixture for testing Android navigation and file uploads.',
            instructions: 'Sample project instructions.',
        },
    ]

    const projectFiles = new Map([
        [
            projectId,
            [
                {
                    id: sampleFileId,
                    name: sampleFile.name,
                    size: sampleFile.size,
                    contentType: sampleFile.contentType,
                    kind: sampleFile.kind,
                    uploadedAt: iso(25),
                },
            ],
        ],
    ])

    const connections: Connection[] = [
        {
            id: 'sample-conn-primary',
            name: 'Sample Model Connection',
            kind: 'openai-compatible',
            status: 'ready',
            defaultModel: 'sample/reasoning-v1',
            lastCheckedAt: iso(10),
            hasKey: true,
        },
    ]

    const toolGrants = new Map([
        [
            dispatcherId,
            [
                {
                    toolId: 'sample.inspect_layout',
                    title: 'Sample layout check',
                    name: 'sample.inspect_layout',
                    grant: 'ask',
                    description: 'Sample tool grant shown in the Android fixture host.',
                    ceiling: 'allow',
                    source: 'built-in',
                    sensitivity: 'low',
                    state: 'available',
                    needsReview: false,
                    alwaysAsks: false,
                },
            ],
        ],
    ])

    const notes = new Map([
        [
            dispatcherId,
            [
                {
                    id: 'sample-note-1',
                    text: 'Sample memory note: prefer concise layout diagnostics.',
                    origin: 'manual',
                    updatedAt: iso(30),
                },
            ],
        ],
    ])

    return {
        bots,
        threads,
        messages,
        recentSearches: [],
        deleted: new Map(),
        projects,
        projectFiles,
        connections,
        toolGrants,
        notes,
        instructions: {
            text: 'Sample shared instructions for ' + (isOps ? 'Sample Field Ops' : 'Sample Staging') + '.',
            blocks: [
                {
                    id: 'sample-block-1',
                    name: 'Sample tone',
                    text: 'Keep sample fixture replies concise and visibly marked as sample data.',
                    enabled: true,
                },
            ],
        },
        approvals: {
            level: 'writes',
            locked: false,
            available: ['writes', 'risky', 'never'],
        },
        files,
    }
}

export function createAndroidFixtureTransport(host: AndroidFixtureHost): Request {
    const now = host.now ?? (() => Date.now())
    const stepDelayMs = host.stepDelayMs ?? 120
    const themes = [...buildThemes(), ...builtinThemes().filter(t => t.id === defaultThemeId)]

    let activeOrigin = DEFAULT_ORIGIN
    let currentPerson: Person | undefined
    let sequence = 100
    let replyStyle = ''
    let typingPrefs: ChatPreferences = { ...DEFAULT_TYPING }
    const spacesByOrigin = new Map<string, Map<string, SpaceFixture>>()
    const activeRuns = new Map<string, ActiveRun>()
    const signalSubscriptions = new Map<number, (event: Activity | Signal) => void>()

    function nextId(prefix: string) {
        sequence += 1
        return `${prefix}-${sequence}`
    }

    function spaceStore(origin: string, spaceId: string): SpaceFixture {
        let map = spacesByOrigin.get(origin)
        if (!map) {
            map = new Map()
            spacesByOrigin.set(origin, map)
        }
        let fixture = map.get(spaceId)
        if (!fixture) {
            fixture = createSpaceFixture(spaceId, now())
            map.set(spaceId, fixture)
        }
        return fixture
    }

    function scopePrefix(origin: string, account: string, space: string) {
        return `${SCOPE_KEY_PREFIX}${encodeKeyPart(origin)}:${encodeKeyPart(account)}:${encodeKeyPart(space)}:`
    }

    function scopedKey(args: Params, category: string, item?: string) {
        const account = String(args.account ?? currentPerson?.account ?? 'sample-account')
        const space = String(args.space ?? SAMPLE_SPACES[0].id)
        const suffix = item ? `${category}:${encodeKeyPart(item)}` : category
        return `${scopePrefix(activeOrigin, account, space)}${suffix}`
    }

    function requireSpace(args: Params): { spaceId: string; store: SpaceFixture } {
        const spaceId = String(args.space ?? SAMPLE_SPACES[0].id)
        return { spaceId, store: spaceStore(activeOrigin, spaceId) }
    }

    function clearAllSubscriptions() {
        signalSubscriptions.clear()
        for (const run of activeRuns.values()) {
            for (const timer of run.timers) clearTimeout(timer)
            run.timers = []
            run.watchers.clear()
        }
        activeRuns.clear()
    }

    function finishRun(run: ActiveRun, status: 'completed' | 'cancelled' | 'failed', replyText?: string) {
        if (run.status !== 'running') return
        run.status = status
        for (const timer of run.timers) clearTimeout(timer)
        run.timers = []
        const store = spaceStore(activeOrigin, run.spaceId)
        const thread = store.threads.find((t) => t.id === run.threadId)
        if (thread) {
            thread.activeRunId = undefined
            thread.lastActivityAt = new Date(now()).toISOString()
            if (status === 'failed') {
                thread.attention = { waitingForYou: false, hasNew: false, failed: true }
            }
        }
        if (status === 'completed' && replyText) {
            const stamp = now()
            const reply: Message = {
                id: nextId('sample-msg'),
                role: 'assistant',
                createdAt: new Date(stamp).toISOString(),
                runId: run.id,
                text: replyText,
                files: [],
                pending: false,
                steers: false,
                owned: false,
                scheduled: false,
                model: 'sample/reasoning-v1',
                tools: run.awaitingApproval ? ['sample.inspect_layout'] : [],
                edited: false,
            }
            const list = store.messages.get(run.threadId) ?? []
            list.push(reply)
            store.messages.set(run.threadId, list)
        }
        for (const watcher of run.watchers.values()) {
            watcher.resolve({ status })
        }
        run.watchers.clear()
        activeRuns.delete(run.id)
        for (const emit of signalSubscriptions.values()) {
            emit({ kind: 'updated', threadId: run.threadId })
        }
    }

    function startRun(run: ActiveRun) {
        const needsApproval = /\bapprove\b/i.test(run.prompt)
        const emitAll = (activity: Activity) => {
            for (const watcher of run.watchers.values()) watcher.emit(activity)
        }
        const t1 = setTimeout(() => {
            if (run.status !== 'running') return
            if (needsApproval) {
                const call = {
                    toolCallId: nextId('sample-call'),
                    toolName: 'sample.inspect_layout',
                    title: 'Sample layout inspection',
                    arguments: JSON.stringify({ screen: 'android-fixture', sample: true }),
                    effect: 'Reads sample layout metadata (no network or device changes).',
                }
                run.awaitingApproval = call
                emitAll({
                    status: 'awaiting_approval',
                    reconnecting: false,
                    text: '',
                    tools: [{ ...call, state: 'awaiting_approval' }],
                })
                return
            }
            emitAll({
                status: 'streaming',
                reconnecting: false,
                text: `Sample fixture reply: received "${run.prompt.slice(0, 120)}".`,
                tools: [],
            })
        }, stepDelayMs)
        run.timers.push(t1)

        if (!needsApproval) {
            const t2 = setTimeout(() => {
                if (run.status !== 'running') return
                finishRun(
                    run,
                    'completed',
                    `Sample fixture reply: received "${run.prompt.slice(0, 120)}".\n\nThis response came from the isolated Android fixture transport while #1839 completes the shared HTTP client.`,
                )
            }, stepDelayMs * 2)
            run.timers.push(t2)
        }
    }

    const transport: Request = async <T>(
        action: string,
        args: Params = {},
        onEvent?: (event: Activity | Signal) => void,
    ): Promise<T> => {
        switch (action) {
            case 'themes':
                return themes as T

            case 'checkServer': {
                const { origin } = readServerAddress(String(args.address ?? ''))
                return { address: normalizeOrigin(origin) } as T
            }

            case 'address': {
                const stored = await host.secureStorage.get(ADDRESS_KEY)
                if (stored) {
                    activeOrigin = stored
                    return stored as T
                }
                return DEFAULT_ORIGIN as T
            }

            case 'resume': {
                const origin = normalizeOrigin(String(args.address ?? activeOrigin))
                if (!origin) return null as T
                activeOrigin = origin
                const raw = await host.secureStorage.get(SESSION_KEY_PREFIX + encodeKeyPart(origin))
                if (!raw) return null as T
                const status = await host.secureStorage.status()
                const parsed = JSON.parse(raw) as { account: string; displayName: string }
                currentPerson = {
                    sessionOnly: status.sessionOnly,
                    account: parsed.account,
                    displayName: parsed.displayName,
                    spaces: SAMPLE_SPACES,
                }
                return currentPerson as T
            }

            case 'login': {
                const origin = normalizeOrigin(String(args.address ?? ''))
                const email = String(args.email ?? '').trim()
                const password = String(args.password ?? '')
                if (!email || !password) {
                    return { problem: 'Enter an email and password to sign in.' } as T
                }
                clearAllSubscriptions()
                activeOrigin = origin
                const account = `sample:${email.toLowerCase()}`
                const displayName = `Sample Operator (${email})`
                const status = await host.secureStorage.status()
                await host.secureStorage.set(ADDRESS_KEY, origin)
                await host.secureStorage.set(
                    SESSION_KEY_PREFIX + encodeKeyPart(origin),
                    JSON.stringify({ account, displayName }),
                )
                currentPerson = {
                    sessionOnly: status.sessionOnly,
                    account,
                    displayName,
                    spaces: SAMPLE_SPACES,
                }
                return currentPerson as T
            }

            case 'logout': {
                clearAllSubscriptions()
                const origin = activeOrigin
                const account = currentPerson?.account
                currentPerson = undefined
                if (origin) {
                    await host.secureStorage.remove(SESSION_KEY_PREFIX + encodeKeyPart(origin))
                    if (account) {
                        await host.secureStorage.clearPrefix(
                            `${SCOPE_KEY_PREFIX}${encodeKeyPart(origin)}:${encodeKeyPart(account)}:`,
                        )
                    }
                }
                return undefined as T
            }

            case 'appearance': {
                const raw = await host.secureStorage.get(scopedKey(args, 'appearance'))
                return (raw ? (JSON.parse(raw) as Appearance) : null) as T
            }

            case 'setAppearance': {
                const value: Appearance = {
                    themeId: String(args.themeId ?? 'daybreak'),
                    mode: (args.mode as Appearance['mode']) ?? 'system',
                    accent: String(args.accent ?? 'theme'),
                    liveness: String(args.liveness ?? 'trail-ticker'),
                }
                await host.secureStorage.set(scopedKey(args, 'appearance'), JSON.stringify(value))
                return value as T
            }

            case 'bots': {
                const { store } = requireSpace(args)
                return store.bots.map((b) => ({ ...b })) as T
            }

            case 'inbox': {
                const { store } = requireSpace(args)
                return store.threads.map((t) => ({ ...t })) as T
            }

            case 'thread': {
                const { store } = requireSpace(args)
                const found = store.threads.find((t) => t.id === args.thread)
                if (!found) throw new Error('Thread not found.')
                return { ...found } as T
            }

            case 'open': {
                const { store } = requireSpace(args)
                const botId = String(args.bot ?? '')
                let thread = store.threads.find((t) => t.botId === botId && t.isMain)
                if (!thread) {
                    thread = {
                        id: nextId('sample-thread'),
                        title: 'Main chat',
                        botId,
                        isMain: true,
                        isShared: false,
                        lastActivityAt: new Date(now()).toISOString(),
                        attention: { waitingForYou: false, hasNew: false, failed: false },
                    }
                    store.threads.unshift(thread)
                    store.messages.set(thread.id, [])
                }
                return { ...thread } as T
            }

            case 'yourChats':
            case 'sideChats': {
                const { store } = requireSpace(args)
                const botId = String(args.bot ?? '')
                const chats = store.threads.filter((t) => action === 'yourChats' ? t.isYours : t.botId === botId && !t.isMain)
                return { chats } as T
            }

            case 'startChat':
            case 'create': {
                const { store, spaceId } = requireSpace(args)
                const own = action === 'startChat'
                const botId = own ? spaceId : String(args.bot ?? '')
                const title = String(args.name ?? 'Sample side chat').trim()
                const thread: Thread = {
                    id: nextId('sample-thread'),
                    title: own ? '' : title,
                    isYours: own,
                    botId,
                    isMain: false,
                    isShared: false,
                    projectId: args.project ? String(args.project) : undefined,
                    lastActivityAt: new Date(now()).toISOString(),
                    attention: { waitingForYou: false, hasNew: false, failed: false },
                }
                store.threads.unshift(thread)
                store.messages.set(thread.id, [])
                return { ...thread } as T
            }

            case 'deleteSide': {
                const { store } = requireSpace(args)
                const id = String(args.thread ?? '')
                store.threads = store.threads.filter((t) => t.id !== id)
                store.messages.delete(id)
                return undefined as T
            }

            case 'history': {
                const { store } = requireSpace(args)
                const id = String(args.thread ?? '')
                const summary = store.threads.find((t) => t.id === id)
                if (!summary) throw new Error('Thread not found.')
                const messages = (store.messages.get(id) ?? []).map((m) => ({ ...m }))
                const page: History = {
                    summary: { ...summary },
                    pageSize: 40,
                    hasEarlier: false,
                    messages,
                }
                return page as T
            }

            case 'seen': {
                const { store } = requireSpace(args)
                const thread = store.threads.find((t) => t.id === args.thread)
                if (thread?.attention) thread.attention.hasNew = false
                return undefined as T
            }

            case 'draft': {
                const key = scopedKey(args, 'draft', String(args.thread ?? ''))
                return (await host.secureStorage.get(key)) as T
            }

            case 'saveDraft': {
                const key = scopedKey(args, 'draft', String(args.thread ?? ''))
                const text = String(args.text ?? '')
                if (!text) await host.secureStorage.remove(key)
                else await host.secureStorage.set(key, text)
                return undefined as T
            }

            case 'parts': {
                const key = scopedKey(args, 'parts', String(args.thread ?? ''))
                return (await host.secureStorage.get(key)) as T
            }

            case 'saveParts': {
                const key = scopedKey(args, 'parts', String(args.thread ?? ''))
                const text = String(args.text ?? '')
                if (!text) await host.secureStorage.remove(key)
                else await host.secureStorage.set(key, text)
                return undefined as T
            }

            case 'attach': {
                const { store } = requireSpace(args)
                // A pasted picture arrives as a ticket and never opens the picker.
                const pasted = typeof args.ticket === 'number'
                if (pasted && !host.takePaste) return { problem: 'Paste the image again.' } as T
                const picked = pasted
                    ? await host.takePaste!(args.ticket as number)
                    : await host.pickFile({
                          mimeTypes: ['*/*'],
                          maxBytes: 10 * 1024 * 1024,
                          purpose: 'attachment',
                      })
                if (!picked) return null as T
                if (picked.problem) return { problem: picked.problem } as T
                if (pasted && picked.thumbnail && typeof args.onThumbnail === 'function') args.onThumbnail(picked.thumbnail)
                if (typeof args.start === 'function') args.thread = await args.start()
                onEvent?.({ kind: 'upload', sent: picked.size || 1, total: picked.size || 1 })
                const previewValue: StoredPreview =
                    picked.previewDataUri ?? (pasted ? picked.thumbnail : undefined) ??
                    (picked.previewText !== undefined
                        ? { text: picked.previewText, cut: Boolean(picked.previewCut) }
                        : null)
                store.files.set(picked.id, previewValue)
                const attachment: Attachment = {
                    id: picked.id,
                    name: picked.name,
                    size: picked.size,
                    contentType: picked.contentType,
                    kind: picked.kind,
                    width: picked.width,
                    height: picked.height,
                }
                return attachment as T
            }

            case 'detach': {
                const { store } = requireSpace(args)
                store.files.delete(String(args.file ?? ''))
                return undefined as T
            }

            case 'choosePortrait': {
                const picked = await host.pickFile({
                    mimeTypes: ['image/png', 'image/jpeg', 'image/webp', 'image/gif'],
                    maxBytes: 4 * 1024 * 1024,
                    purpose: 'portrait',
                })
                if (!picked) return null as T
                if (picked.problem) return { problem: picked.problem } as T
                if (!picked.previewDataUri) {
                    return { problem: 'Select a PNG, JPEG, WebP, or GIF image up to 4 MB.' } as T
                }
                return { uri: picked.previewDataUri } as T
            }

            case 'preview': {
                const { store } = requireSpace(args)
                return (store.files.get(String(args.file ?? '')) ?? null) as T
            }

            case 'picture': {
                const { store } = requireSpace(args)
                const value = store.files.get(String(args.file ?? ''))
                return (typeof value === 'string' ? value : null) as T
            }

            case 'send': {
                const { spaceId, store } = requireSpace(args)
                const threadId = String(args.thread ?? '')
                const thread = store.threads.find((t) => t.id === threadId)
                if (!thread) throw new Error('Thread not found.')
                const stamp = now()
                const fileIds = Array.isArray(args.files) ? args.files.map(String) : []
                const attachedFiles: StoredFile[] = fileIds.map((fileId) => ({
                    id: fileId,
                    name: fileId,
                    size: 0,
                    contentType: 'application/octet-stream',
                    kind: typeof store.files.get(fileId) === 'string' ? 'image' : 'text',
                }))
                const list = store.messages.get(threadId) ?? []
                const quoted = args.quote ? list.find((m) => m.id === args.quote) : undefined
                const text = String(args.text ?? '')
                const userMessage: Message = {
                    id: nextId('sample-msg'),
                    role: 'user',
                    createdAt: new Date(stamp).toISOString(),
                    text,
                    files: attachedFiles,
                    quote: quoted
                        ? { id: quoted.id, author: quoted.role === 'user' ? 'You' : 'Sample Bot', text: quoted.text.slice(0, 120) }
                        : undefined,
                    pending: false,
                    steers: args.busy === 'steer',
                    owned: true,
                    scheduled: false,
                    tools: [],
                    edited: false,
                }
                list.push(userMessage)
                store.messages.set(threadId, list)
                const runId = nextId('sample-run')
                thread.activeRunId = runId
                thread.lastActivityAt = new Date(stamp).toISOString()
                const run: ActiveRun = {
                    id: runId,
                    threadId,
                    spaceId,
                    prompt: text || '(file attachment)',
                    status: 'running',
                    timers: [],
                    watchers: new Map(),
                }
                activeRuns.set(runId, run)
                startRun(run)
                return { message: userMessage, run: runId } as T
            }

            case 'watch': {
                const runId = String(args.run ?? '')
                const subscriptionId = Number(args.subscription ?? 0)
                const run = activeRuns.get(runId)
                if (!run || run.status !== 'running') {
                    return { status: run?.status ?? 'completed' } as T
                }
                return await new Promise<T>((resolve) => {
                    run.watchers.set(subscriptionId, {
                        emit: (event) => onEvent?.(event),
                        resolve: (end) => resolve(end as T),
                    })
                    if (run.awaitingApproval) {
                        onEvent?.({
                            status: 'awaiting_approval',
                            reconnecting: false,
                            text: '',
                            tools: [{ ...run.awaitingApproval, state: 'awaiting_approval' }],
                        })
                    }
                })
            }

            case 'unwatch': {
                const subscriptionId = Number(args.subscription ?? 0)
                signalSubscriptions.delete(subscriptionId)
                if (args.run) {
                    const run = activeRuns.get(String(args.run))
                    run?.watchers.delete(subscriptionId)
                }
                return undefined as T
            }

            case 'stop': {
                const run = activeRuns.get(String(args.run ?? ''))
                if (run) finishRun(run, 'cancelled')
                return undefined as T
            }

            case 'answer': {
                const run = activeRuns.get(String(args.run ?? ''))
                if (run && run.status === 'running') {
                    const approved = Boolean(args.approve)
                    finishRun(
                        run,
                        'completed',
                        approved
                            ? 'Sample tool call approved once. Layout check passed.'
                            : 'Sample tool call denied. Continuing without running the tool.',
                    )
                }
                return undefined as T
            }

            case 'signals': {
                const subscriptionId = Number(args.subscription ?? 0)
                if (onEvent) signalSubscriptions.set(subscriptionId, onEvent)
                return undefined as T
            }

            case 'chatsModel': {
                const sample = {
                    modelConnectionId: 'sample-conn-primary', model: 'sample/reasoning-v1',
                    name: 'Sample Reasoning v1', connectionName: 'Sample Provider',
                }
                return { chosen: null, byDefault: null, current: sample } as T
            }

            case 'models':
            case 'choose': {
                return {
                    chosen: args.model ? String(args.model) : 'sample/reasoning-v1',
                    botModel: 'sample/reasoning-v1',
                    botModelName: 'Sample Reasoning v1',
                    models: [
                        {
                            name: 'Sample Reasoning v1',
                            model: 'sample/reasoning-v1',
                            provider: 'Sample Provider',
                            connectionId: 'sample-conn-primary',
                            reasoningEfforts: ['low', 'medium', 'high'],
                            webSearch: true,
                        },
                        {
                            name: 'Sample Fast v1',
                            model: 'sample/fast-v1',
                            provider: 'Sample Provider',
                            connectionId: 'sample-conn-primary',
                            webSearch: false,
                        },
                    ],
                    unavailable: [],
                } as T
            }

            case 'typing': {
                const { space: _s, account: _a, ...updates } = args
                typingPrefs = { ...typingPrefs, ...(updates as Partial<ChatPreferences>) }
                return { ...typingPrefs } as T
            }

            case 'search': {
                const { store } = requireSpace(args)
                const query = String(args.query ?? '').trim().toLowerCase()
                const hits: SearchHit[] = []
                for (const [threadId, list] of store.messages.entries()) {
                    const thread = store.threads.find((t) => t.id === threadId)
                    const bot = store.bots.find((b) => b.id === thread?.botId)
                    if (!query || !thread || !bot) continue
                    for (const msg of list) {
                        const start = msg.text.slice(0, 120).toLowerCase().indexOf(query)
                        if (start < 0) continue
                        hits.push({
                            threadId,
                            messageId: msg.id,
                            botId: bot.id,
                            botName: bot.name,
                            threadTitle: thread.title,
                            inMainConversation: thread.isMain,
                            fromBot: msg.role !== 'user',
                            sentAt: msg.createdAt,
                            snippet: msg.text.slice(0, 120),
                            matches: [{ start, length: query.length }],
                            delegated: false,
                        })
                    }
                }
                return { hits, indexed: true, window: 0 } satisfies SearchResults as T
            }

            case 'recentSearches':
                return requireSpace(args).store.recentSearches.slice(0, args.all ? undefined : 9) as T

            case 'recordSearch': {
                const { store } = requireSpace(args)
                const row = { id: nextId('sample-search'), query: String(args.query) }
                store.recentSearches = [row, ...store.recentSearches.filter((r) => r.query !== row.query)]
                return row as T
            }

            case 'removeRecentSearch':
            case 'clearRecentSearches': {
                const { store } = requireSpace(args)
                store.recentSearches = action === 'clearRecentSearches' ? [] : store.recentSearches.filter((r) => r.id !== args.id)
                return undefined as T
            }

            case 'react':
            case 'reactions': {
                const { store } = requireSpace(args)
                const list = store.messages.get(String(args.thread ?? '')) ?? []
                const msg = list.find((m) => m.id === args.message)
                if (!msg) return [] as T
                const current: Reaction[] = msg.reactions ? msg.reactions.map((r) => ({ ...r })) : []
                if (action === 'react' && args.key) {
                    const key = String(args.key)
                    const existing = current.find((r) => r.key === key)
                    if (existing) {
                        if (existing.mine) {
                            existing.mine = false
                            existing.count -= 1
                        } else {
                            existing.mine = true
                            existing.count += 1
                        }
                    } else {
                        current.push({ key, count: 1, mine: true })
                    }
                    msg.reactions = current.filter((r) => r.count > 0)
                }
                return (msg.reactions ?? []) as T
            }

            case 'removeTurn': {
                const { store } = requireSpace(args)
                const threadId = String(args.thread ?? '')
                const messageId = String(args.message ?? '')
                const list = store.messages.get(threadId) ?? []
                const found = list.find((m) => m.id === messageId)
                if (found) {
                    store.deleted.set(messageId, { threadId, message: found })
                    store.messages.set(
                        threadId,
                        list.filter((m) => m.id !== messageId),
                    )
                }
                return { ids: [messageId], undoUntil: new Date(now() + 10_000).toISOString() } as T
            }

            case 'undoTurn': {
                const { store } = requireSpace(args)
                const messageId = String(args.message ?? '')
                const saved = store.deleted.get(messageId)
                if (saved) {
                    const list = store.messages.get(saved.threadId) ?? []
                    list.push(saved.message)
                    store.messages.set(saved.threadId, list)
                    store.deleted.delete(messageId)
                }
                return undefined as T
            }

            case 'rewrite': {
                const { store } = requireSpace(args)
                const list = store.messages.get(String(args.thread ?? '')) ?? []
                const msg = list.find((m) => m.id === args.message)
                if (!msg) throw new Error('Message not found.')
                msg.text = String(args.text ?? msg.text)
                msg.edited = true
                return { ...msg } as T
            }

            case 'fork': {
                const { store } = requireSpace(args)
                const source = store.threads.find((t) => t.id === args.thread)
                if (!source) throw new Error('Thread not found.')
                const copy: Thread = {
                    ...source,
                    id: nextId('sample-fork'),
                    title: `Sample fork of ${source.title || 'chat'}`,
                    isMain: false,
                    lastActivityAt: new Date(now()).toISOString(),
                }
                store.threads.unshift(copy)
                store.messages.set(copy.id, [...(store.messages.get(source.id) ?? [])])
                return copy as T
            }

            case 'clearContext':
            case 'restoreContext': {
                const { store } = requireSpace(args)
                const thread = store.threads.find((t) => t.id === args.thread)
                if (!thread) throw new Error('Thread not found.')
                thread.contextFromPosition = action === 'clearContext' ? 1 : null
                return { ...thread } as T
            }

            case 'move': {
                const { store } = requireSpace(args)
                const thread = store.threads.find((t) => t.id === args.thread)
                if (!thread) throw new Error('Thread not found.')
                thread.projectId = args.project ? String(args.project) : undefined
                return { ...thread } as T
            }

            case 'export':
                return 'Sample export ready (fixture mode does not write external files).' as T

            case 'summary':
                return { text: 'Sample conversation summary.', messageCount: 2 } as T

            case 'projects': {
                const { store } = requireSpace(args)
                return store.projects.map((p) => ({ ...p })) as T
            }

            case 'getProject': {
                const { store } = requireSpace(args)
                const project = store.projects.find((p) => p.id === args.project)
                if (!project) throw new Error('Project not found.')
                return { ...project } as T
            }

            case 'project': {
                const { store } = requireSpace(args)
                const projectId = String(args.project ?? '')
                return store.threads.filter((t) => t.projectId === projectId) as T
            }

            case 'projectFiles': {
                const { store } = requireSpace(args)
                return (store.projectFiles.get(String(args.project ?? '')) ?? []) as T
            }

            case 'createProject': {
                const { store } = requireSpace(args)
                const project: Project = {
                    id: nextId('sample-project'),
                    name: String(args.name ?? 'Sample Project').trim(),
                    description: 'Sample project created in Android fixture mode.',
                    instructions: '',
                    botIds: store.bots.map((b) => b.id),
                }
                store.projects.unshift(project)
                store.projectFiles.set(project.id, [])
                return { ...project } as T
            }

            case 'editProject': {
                const { store } = requireSpace(args)
                const project = store.projects.find((p) => p.id === args.project)
                if (!project) throw new Error('Project not found.')
                if (typeof args.name === 'string') project.name = args.name
                if (typeof args.description === 'string') project.description = args.description
                if (typeof args.instructions === 'string') project.instructions = args.instructions
                return { ...project } as T
            }

            case 'uploadProjectFile': {
                const { store } = requireSpace(args)
                const projectId = String(args.project ?? '')
                const picked = await host.pickFile({
                    mimeTypes: ['*/*'],
                    maxBytes: 10 * 1024 * 1024,
                    purpose: 'project',
                })
                if (!picked) return null as T
                if (picked.problem) throw new Error(picked.problem)
                const previewValue: StoredPreview =
                    picked.previewDataUri ??
                    (picked.previewText !== undefined
                        ? { text: picked.previewText, cut: Boolean(picked.previewCut) }
                        : null)
                store.files.set(picked.id, previewValue)
                const entry = {
                    id: picked.id,
                    name: picked.name,
                    size: picked.size,
                    contentType: picked.contentType,
                    kind: picked.kind,
                    uploadedAt: new Date(now()).toISOString(),
                }
                const list = store.projectFiles.get(projectId) ?? []
                list.unshift(entry)
                store.projectFiles.set(projectId, list)
                return entry as T
            }

            case 'connections': {
                const { store } = requireSpace(args)
                return store.connections.map((c) => ({ ...c })) as T
            }

            case 'toolConnections':
                return [] as T

            case 'connectionTools':
                return [] as T

            case 'catalog':
                return [
                    {
                        id: 'sample/reasoning-v1',
                        name: 'Sample Reasoning v1',
                        supportsVision: true,
                        supportsTools: true,
                    },
                    {
                        id: 'sample/fast-v1',
                        name: 'Sample Fast v1',
                        supportsVision: false,
                        supportsTools: true,
                    },
                ] as T

            case 'fetchCatalog':
                return {
                    succeeded: true,
                    models: [
                        { id: 'sample/reasoning-v1', name: 'Sample Reasoning v1', supportsVision: true, supportsTools: true },
                    ],
                } as T

            case 'tools': {
                const { store } = requireSpace(args)
                return (store.toolGrants.get(String(args.bot ?? '')) ?? []) as T
            }

            case 'grant': {
                const { store } = requireSpace(args)
                const list = store.toolGrants.get(String(args.bot ?? '')) ?? []
                const item = list.find((t) => t.toolId === args.tool)
                if (!item) throw new Error('Tool not found.')
                item.grant = String(args.grant ?? item.grant)
                return { ...item } as T
            }

            case 'memory': {
                const { store } = requireSpace(args)
                return {
                    enabled: true,
                    notes: store.notes.get(String(args.bot ?? '')) ?? [],
                } as T
            }

            case 'aboutYou':
                return { notes: [], used: 0, limit: 8000 } as T

            case 'context':
                return { tokens: 0, parts: [] } as T

            case 'exchanges':
                return { entries: [], next: null } as T
            case 'fileLibrary':
                return { entries: [], next: null } as T
            case 'fileVersions':
                return [] as T

            case 'approvals': {
                const { store } = requireSpace(args)
                return readApprovals({ ...store.approvals, inForce: store.approvals.level }) as T
            }

            case 'setApprovals': {
                const { store } = requireSpace(args)
                store.approvals = {
                    ...store.approvals,
                    level: String(args.level ?? store.approvals.level),
                    locked: Boolean(args.locked ?? store.approvals.locked),
                }
                return readApprovals({ ...store.approvals, inForce: store.approvals.level }) as T
            }

            case 'replyStyle':
                return {
                    style: replyStyle,
                    presets: [{ name: 'Sample concise', text: 'Keep sample replies short.' }],
                    limit: 1000,
                } as T

            case 'setReplyStyle':
                replyStyle = String(args.style ?? '')
                return { style: replyStyle } as T

            case 'instructions': {
                const { store } = requireSpace(args)
                return {
                    shared: store.instructions,
                    blockLimit: 8,
                    nameLimit: 80,
                    textLimit: 4000,
                    limit: 8000,
                } as T
            }

            case 'setInstructions': {
                const { store } = requireSpace(args)
                if (typeof args.text === 'string') store.instructions.text = args.text
                return { shared: store.instructions } as T
            }

            case 'simliSettings':
            case 'talkingAvatarSettings':
                requireSpace(args)
                return { available: false, connected: false } as T

            case 'voiceOptions':
                return {
                    listen: { sources: [] },
                    speak: { sources: [] },
                    live: { sources: [] },
                    limits: {},
                } as T

            case 'crewUsage':
                return {
                    periods: [{ id: 'sample-7d', name: 'Sample 7 days' }],
                    rows: [],
                    empty: true,
                } as T

            case 'runs':
                return { runs: [] } as T

            case 'waiting':
                return { calls: [] } as T

            case 'definition': {
                const { store } = requireSpace(args)
                const bot = store.bots.find((b) => b.id === args.bot)
                if (!bot) throw new Error('Bot not found.')
                return {
                    ...bot,
                    handleChosen: true,
                    followsName: false,
                    descriptionForBots: bot.purpose ?? '',
                    instructions: 'Sample bot instructions.',
                    modelConnectionId: 'sample-conn-primary',
                    approvalLevel: 'space',
                    sandboxPolicy: 'none',
                    memoryEnabled: false,
                    acceptsBotRequests: false,
                    initiativeAllowed: false,
                    ignoresSpaceInstructions: false,
                    suggestRules: false,
                } satisfies Definition as T
            }

            case 'dreams':
            case 'skillFixes':
                return [] as T

            case 'newBot':
                return nextId('sample-bot-key') as T

            case 'pauseBot':
            case 'resumeBot': {
                const { store } = requireSpace(args)
                const bot = store.bots.find((b) => b.id === args.bot)
                if (!bot) throw new Error('Bot not found.')
                bot.status = action === 'pauseBot' ? 'paused' : 'active'
                return { status: bot.status } as T
            }

            case 'notifications':
            case 'enableNotifications':
            case 'disableNotifications':
            case 'syncNotifications':
            case 'rotateNotifications':
                return { status: 'unconfigured', problem: 'This app cannot turn notifications on yet.' } as T
            case 'unifiedPushOptions':
                return { distributors: [], problem: 'UnifiedPush is not available on this host.' } as T
            case 'enableUnifiedPush':
                return {
                    status: 'unconfigured',
                    problem: 'UnifiedPush is not available on this host.',
                    available: false,
                    permission: 'unavailable',
                } as T

            default:
                throw new Error(`Sample fixture action "${action}" is not implemented yet (handled by #1839).`)
        }
    }

    return transport
}
