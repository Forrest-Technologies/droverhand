import { SandboxGrantError } from '../../src/botSandboxHandlers'
// Offline review entry. Only the review host imports this file.
import React, { useRef, useState } from 'react'
import { View } from 'react-native'
import Crew from '../../src/Crew'
import { Button, Characters, T, s } from '../../src/ui'
import { charactersFor } from '../../src/poses'
import type { Bot, Params, Request } from '../../src/client'
import { useTheme } from '../../src/theme'
import type { Guard } from '../../src/useEditorExit'

import {
    draftFrom,
    editsFromAction,
    previewDefinition,
    readBotDetail,
    toCrewDefinition,
} from '../../src/botDefinition'
import { readerChoices } from '../../src/botModel'
import { descendantsOf } from '../../src/botLifecycle'

const connectionId = '22222222-2222-4222-8222-222222222222'
const catalog = ['night-planner', 'star-map'].map((model, index) => ({
    model,
    state: 'available',
    displayName: index ? 'Star map' : 'Night planner',
    traits: [],
    lastSeenAt: '',
    capabilities: {
        reasoningEfforts: index ? [] : ['low', 'high'],
        webSearch: !index,
        structuredOutput: !index,
        toolCalling: true,
        maxOutputSize: index ? 1024 : 8192,
        vision: !!index,
    },
}))
const scout = {
    id: '000000',
    name: 'Scout',
    handle: 'scout',
    status: 'active',
    model: 'night-planner',
    purpose: 'Plan observing nights for the astronomy club.',
    instructions: 'Choose a clear night, check the moonrise and suggest an accessible spot for our group.',
    modelConnectionId: connectionId,
    followsName: true,
    approvalLevel: 'space',
    memoryEnabled: true,
    acceptsBotRequests: true,
    initiativeAllowed: false,
    ignoresSpaceInstructions: false,
    suggestRules: true,
    sandboxPolicy: 'private',
    modelSettings: { webSearch: 'off' },
    memorySettings: { enabled: true, compaction: 'summarization' },
    sandboxSettings: { network: 'off', desktop: true, allowedHosts: [] },
    buildLimits: {},
    runLimits: {},
    depth: 0,
    sandboxSharedWith: [],
}
const crew = [
    scout,
    {
        ...scout,
        id: '000001',
        name: 'Pip',
        handle: 'pip',
        parentBotId: scout.id,
        liveFace: true,
        talkingAvatarId: 'sample-pip',
        purpose: 'Find a step-free route to the viewing spot.',
        instructions: 'Check each route for stairs and steep slopes.',
    },
    {
        ...scout,
        id: '000002',
        name: 'Fern',
        handle: 'fern',
        parentBotId: scout.id,
        purpose: 'Write invitations and packing lists.',
        instructions: 'Give the time and place first.',
        status: 'paused',
    },
]
const voice = (model: string, voice: string) => ({
    sources: [
        { connectionId, connectionName: 'Observatory', model, allowCustomVoice: true, isServer: false },
    ],
    selected: { connectionName: 'Observatory', model, voice },
})

export default function Editor({
    failLoad = false,
    failSave = false,
    empty = false,
    loading = false,
}: {
    failLoad?: boolean
    failSave?: boolean
    empty?: boolean
    loading?: boolean
}) {
    const guard: Guard = useRef(null)
    const c = useTheme()
    const [bots, setBots] = useState<Bot[]>(crew)
    const [other, show] = useState('')
    const loadError = useRef(failLoad),
        saveError = useRef(failSave)
    const [granted, grant] = useState(false)
    const [offHere, optOut] = useState(false)
    const [enabled, schedule] = useState(true)
    const [review, needsReview] = useState(true)
    const tool = {
        toolId: 'plan',
        title: 'Plan route',
        name: 'route',
        description: 'Find an accessible route.',
        needsReview: review,
        canReview: review,
        connectionName: 'Observatory',
        ceiling: 'ask',
        grant: 'off',
        ceilingBotName: 'Scout',
    }
    const request: Request = async <T,>(action: string, args: Params = {}) => {
        const bot = bots.find((b) => b.id === args.bot)
        const add = (newBot: Bot) => setBots([...bots, newBot])
        switch (action) {
            case 'definition':
                if (loading) return new Promise<T>(() => {})
                if (loadError.current) {
                    loadError.current = false
                    throw new Error('Sample load failed. Check your connection.')
                }
                return toCrewDefinition(
                    draftFrom(
                        readBotDetail({
                            ...bot,
                            descriptionForBots: bot?.purpose ?? '',
                            avatar: { emoji: bot?.emoji, liveFace: bot?.liveFace },
                        }),
                    ),
                ) as T
            case 'newBot':
                return String(bots.length) as T
            case 'connections':
                return (
                    empty ? [] : [{ id: connectionId, name: 'Observatory', defaultModel: scout.model }]
                ) as T
            case 'catalog':
                return catalog as T
            case 'modelOptions':
                if (empty) return { catalog: [], readers: [] } as T
                return {
                    catalog,
                    readers: readerChoices(await request('connections'), { [connectionId]: catalog }),
                    spaceDefault: {
                        modelConnectionId: connectionId,
                        model: scout.model,
                        sandboxChangeable: true,
                    },
                } as T
            case 'listVoices':
                return [
                    { id: 'River', name: 'River' },
                    { id: 'Dawn', name: 'Dawn' },
                ] as T
            case 'botAvatar':
                return {
                    simli: { available: true, connected: !empty },
                    talkingAvatar: { available: true, connected: !empty },
                } as T
            case 'listSimliFaces':
                return [{ id: '33333333-3333-4333-8333-333333333333', name: 'Sky' }] as T
            case 'approvals':
                return {
                    inForce: 'writes',
                    levels: [
                        { value: 'writes', allowed: true, title: 'Ask before writes' },
                        { value: 'risky', allowed: true, title: 'Ask before risky actions' },
                    ],
                } as T
            case 'voiceOptions':
                return {
                    listen: { sources: [] },
                    speak: voice('reader', 'Echo'),
                    live: voice('call', 'Reed'),
                    limits: {},
                } as T
            case 'sandbox':
                return {
                    options: { available: true, desktop: true },
                    settingsShown: true,
                    settings: { desktop: true },
                    status: { hasSandbox: true, state: 'paused' },
                    gitLine: 'Git — sample-observatory (read)',
                    tools: [
                        {
                            toolId: 'run',
                            source: 'builtin',
                            name: 'sandbox.run',
                            title: 'Run commands',
                            grant: granted ? 'ask' : 'off',
                            ceiling: 'ask',
                        },
                        {
                            toolId: 'screen',
                            source: 'builtin',
                            name: 'computer.click',
                            title: 'Click the screen',
                            grant: 'off',
                            ceiling: 'off',
                        },
                    ],
                } as T
            case 'retrySandboxGrants':
                if (JSON.stringify(args.remaining) !== JSON.stringify({ run: 'ask' }))
                    throw new Error('Expected one remaining grant.')
                grant(true)
                return {} as T
            case 'rules':
                return empty
                    ? ([] as T)
                    : ([
                          {
                              id: 'track',
                              name: 'Protect the guest list',
                              allBots: true,
                              locked: true,
                              enabled: true,
                              effect: 'block',
                              checkpoint: 'before_reply',
                              conditions: [],
                          },
                          {
                              id: 'check',
                              name: 'Check directions',
                              allBots: true,
                              enabled: true,
                              offHere,
                              effect: 'ask',
                              checkpoint: 'before_tool',
                              conditions: [{ kind: 'tool_is', tools: ['route'] }],
                          },
                      ] as T)
            case 'setSpaceRuleForBot':
                if (args.rule !== 'check' || !args.reviewed) throw new Error('Review this rule first.')
                optOut(!args.on)
                return {} as T
            case 'routines':
                return empty
                    ? ([] as T)
                    : ([
                          {
                              id: 'moon',
                              trigger: 'time',
                              cron: '0 17 * * *',
                              timeZone: 'America/New_York',
                              prompt: 'Check the moonrise',
                              enabled,
                          },
                      ] as T)
            case 'disableRoutine':
            case 'updateRoutine':
                if (args.routine !== 'moon' || !args.reviewed)
                    throw new Error('Review this schedule first.')
                schedule(action === 'updateRoutine')
                return {} as T
            case 'tools':
                return [tool] as T
            case 'toolChange':
                return {
                    ...tool,
                    reviewed: { title: 'Plan route', description: 'Find a route.', inputSchema: '{}' },
                    inputSchema: '{"type":"object"}',
                    definitionHash: 'sample',
                    connectionId,
                } as T
            case 'acceptToolChange':
                if (args.definitionHash !== 'sample') throw new Error('Reload the definition.')
                needsReview(false)
                return { ...tool, needsReview: false } as T
            case 'removeBot': {
                const below = descendantsOf(
                    bots.map((b) => ({ ...b, parentBotId: b.parentBotId ?? null })),
                    bot!.id,
                )
                if (below.length && !args.beneath) throw new Error('Choose what happens to the team.')
                setBots(
                    bots
                        .filter(
                            (b) =>
                                b !== bot &&
                                !(args.beneath === 'remove' && below.some((item) => item.id === b.id)),
                        )
                        .map((b) =>
                            b.parentBotId === bot!.id ? { ...b, parentBotId: bot!.parentBotId } : b,
                        ),
                )
                return { removed: true, id: bot!.id } as T
            }
            case 'choosePortrait':
                return {
                    problem: 'Sample files are unavailable. Try a symbol or the drawn character.',
                } as T
            case 'duplicateBot': {
                const copy = {
                    ...bot!,
                    id: String(bots.length),
                    name: bot!.name + ' copy',
                    handle: bot!.handle + '-copy',
                    status: 'active',
                    parentBotId: undefined,
                }
                add(copy)
                return copy as T
            }
            case 'makeBot':
                add({
                    ...scout,
                    ...args,
                    id: String(args.key),
                    name: String(args.name),
                    handle: String(args.name).toLowerCase(),
                    purpose: '',
                    parentBotId: args.parent as string,
                })
                break
            case 'moveBot':
            case 'pauseBot':
            case 'resumeBot':
            case 'saveSandbox':
            case 'updateBot': {
                if (saveError.current) {
                    saveError.current = false
                    throw new Error('Sample save failed. Your draft is here. Try saving again.')
                }
                if (action === 'updateBot' || action === 'saveSandbox') {
                    const draft = previewDefinition(readBotDetail(args.saved), editsFromAction(args))
                    const next = {
                        ...draft,
                        parentBotId: draft.parentBotId ?? undefined,
                        purpose: draft.descriptionForBots,
                        emoji: draft.avatar.emoji ?? undefined,
                        liveFace: !!(draft.simliFaceId || draft.talkingAvatarId),
                    }
                    setBots(bots.map((item) => (item === bot ? next : item)))
                    if (action === 'saveSandbox') {
                        if (JSON.stringify(args.stagedGrants) !== JSON.stringify({ run: 'ask' }))
                            throw new Error('Expected ask.')
                        throw new SandboxGrantError(
                            'Sample grant failed after saving the bot.',
                            503,
                            [],
                            { run: 'ask' },
                            toCrewDefinition(draftFrom(draft)),
                        )
                    }
                    return next as T
                }
                const next = {
                    ...bot!,
                    ...args,
                    ...(args.limits as object),
                    ...('description' in args && { purpose: String(args.description) }),
                    ...('symbol' in args && { emoji: String(args.symbol) }),
                    ...('approval' in args && { approvalLevel: args.approval }),
                    ...('parent' in args && { parentBotId: args.parent as string }),
                    status:
                        action === 'pauseBot' ? 'paused' : action === 'resumeBot' ? 'active' : bot!.status,
                }
                setBots(bots.map((item) => (item === bot ? next : item)))
                return next as T
            }
            default:
                throw new Error('Unknown sample request.')
        }
        return undefined as T
    }
    return (
        <Characters.Provider value={charactersFor(bots)}>
            <View style={[s.fill, { backgroundColor: c.base }]}>
                {other ? (
                    <View style={s.page}>
                        <T kind="title">{other}</T>
                        <T>Only the bot editor is available in this sample.</T>
                        <Button title="Return to crew" press={() => show('')} />
                    </View>
                ) : (
                    <Crew
                        beforeLeave={guard}
                        space="Sample observatory"
                        manage
                        bots={bots}
                        request={request}
                        loading={false}
                        open={(b) => show('Chat with ' + b.name)}
                        connections={() => show('Connections')}
                        reload={() => setBots((current) => [...current])}
                    />
                )}
            </View>
        </Characters.Provider>
    )
}
