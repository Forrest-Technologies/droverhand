// Offline review entry. Only the review host imports this file.
import React, { useRef, useState } from 'react'
import { View } from 'react-native'
import Crew from '../../src/Crew'
import { Button, Characters, T, s } from '../../src/ui'
import { charactersFor } from '../../src/poses'
import type { Bot, Params, Request } from '../../src/client'
import { useTheme } from '../../src/theme'
import type { Guard } from '../../src/useEditorExit'

const scout = {
    id: '000000',
    name: 'Scout',
    handle: 'scout',
    status: 'active',
    model: 'night-planner',
    purpose: 'Plan observing nights for the astronomy club.',
    instructions:
        'Choose a clear night, check the moonrise and suggest an accessible spot for our group.',
    modelConnectionId: 'one',
    followsName: true,
    approvalLevel: 'space',
    memoryEnabled: true,
    acceptsBotRequests: true,
    initiativeAllowed: false,
    ignoresSpaceInstructions: false,
    suggestRules: true,
    sandboxPolicy: 'Private',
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
    sources: [],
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
                return { ...bot, descriptionForBots: bot?.purpose } as T
            case 'newBot':
                return String(bots.length) as T
            case 'connections':
                return (
                    empty ? [] : [{ id: 'one', name: 'Observatory', defaultModel: scout.model }]
                ) as T
            case 'catalog':
                return ['night-planner', 'star-map'].map((model) => ({ model, capabilities: {} })) as T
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
            case 'tools':
                return [] as T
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
            case 'updateBot': {
                if (saveError.current) {
                    saveError.current = false
                    throw new Error('Sample save failed. Your draft is here. Try saving again.')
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
                        action === 'pauseBot'
                            ? 'paused'
                            : action === 'resumeBot'
                              ? 'active'
                              : bot!.status,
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
