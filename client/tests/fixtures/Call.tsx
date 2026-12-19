// Labeled, silent review host. Never imported by a shipped entry point.
import React from 'react'
import { View } from 'react-native'
import App from '../../src/App'
import { configureTransport, type Params } from '../../src/client'
import { defaults } from '../../src/typing'
import { initial, palette } from '../../src/theme'
import { T, s } from '../../src/ui'

type Sample = {
    scenario?: string
    light?: boolean
    themes?: unknown[]
    record?: (action: string, args: Params) => void
}

export function sampleCall({ scenario, light, themes, record }: Sample = {}) {
    const bot = {
        id: '000000',
        name: scenario === 'long' ? 'Scout from the astronomy club at the visitor center' : 'Scout',
        handle: 'scout',
        model: 'Night planner',
        status: 'active',
        liveFace: true,
    }
    const thread = {
        id: 'club',
        title: 'Observing night',
        botId: bot.id,
        isMain: true,
        isShared: false,
        lastActivityAt: '2026-12-17T12:00:00Z',
    }
    const messages = [
        'Will the moon be up when we get there?',
        'It rises after midnight. We’ll have two hours of dark sky at the overlook.',
    ].map((text, i) => ({
        id: String(i),
        text,
        role: i ? 'assistant' : 'user',
        owned: !i,
        timeLabel: '7:16 pm',
        files: [],
        tools: [],
    }))
    let attempt = 0
    let tick = 0
    let view: Record<string, unknown> | null = null
    const status = () => ({
        available: scenario !== 'unsupported',
        videoAvailable: scenario !== 'voice',
        view,
    })
    async function respond(action: string, args: Params = {}) {
        switch (action) {
            case 'address':
                return 'https://sample.invalid'
            case 'resume':
                return {
                    account: 'reader',
                    spaces: [{ id: 'space', name: 'Sample astronomy club', role: 'owner' }],
                }
            case 'themes':
                return themes ?? []
            case 'appearance':
                return { ...initial, mode: light ? 'light' : 'dark' }
            case 'typing':
                return defaults
            case 'bots':
                return [bot]
            case 'inbox':
                return [thread]
            case 'open':
                return thread
            case 'models':
                return { models: [], botModelName: bot.model }
            case 'history':
                return { summary: thread, messages, pageSize: 20, hasEarlier: false }
            case 'draft':
                return null
            case 'parts':
                return null
        }
        if (action !== 'callStatus' && !action.endsWith('Call')) return null
        record?.(action, args)
        if (args.thread !== thread.id || args.space !== 'space' || args.account !== 'reader')
            throw Error('Wrong sample scope')
        if (scenario === 'unmapped') throw Error('Unknown action')
        if (action === 'startCall') {
            if (view) return status()
            attempt++
            tick = 0
            view = { phase: 'connecting', audio: { muted: false }, face: 'still', videoRequested: false }
            if (attempt === 1 && (scenario === 'permission' || scenario === 'refused')) {
                view.phase = 'not-started'
                view.problem =
                    scenario === 'permission'
                        ? 'Allow DroverHand to use the microphone in Settings, then try again.'
                        : 'Calls are off in this space. Ask a space administrator to enable them.'
            }
            if (scenario === 'rejected') throw Error('Private diagnostic')
            if (scenario === 'pending') {
                const late = status()
                await new Promise<void>((resolve) => setTimeout(resolve, 1000))
                return late
            }
        } else if (action === 'endCall') {
            view = null
        } else if (view && view.phase !== 'not-started') {
            view = { ...view }
            if (scenario === 'offline' && tick === 2) throw Error('Lost connection')
            if (action === 'muteCall') view.audio = { muted: args.muted }
            if (action === 'videoCall') {
                view.videoRequested = args.on
                view.face = args.on ? 'stalled' : 'still'
                view.note = args.on ? 'The live avatar is unavailable. You can keep talking.' : null
            }
            if (action === 'callStatus') tick++
            const muted = (view.audio as { muted: boolean }).muted
            view.phase =
                tick < 2
                    ? 'connecting'
                    : muted
                      ? 'muted'
                      : tick < 6
                        ? 'listening'
                        : tick < 8
                          ? 'thinking'
                          : 'speaking'
            if (tick >= 6) view.personWords = 'Where should we meet?'
            if (tick >= 8)
                view.botWords =
                    scenario === 'long'
                        ? 'Let’s meet inside the visitor center, by the map of the night sky. I’ll keep the same start time. We can pick up the red lights there and take the paved trail to the overlook. If the clouds roll in, the club has a room reserved for a talk about finding the summer constellations. Anyone arriving late can check the noticeboard at the front desk for our location.'
                        : 'Let’s meet inside the visitor center. I’ll keep the same start time.'
            if (scenario === 'lost' && tick >= 4) {
                view.phase = 'ended'
                view.problem = 'The call was disconnected. Call again to go on.'
            }
        }
        return status()
    }
    configureTransport(async <T,>(action: string, args?: Params) => (await respond(action, args)) as T)
    return function SampleCall() {
        const c = palette(initial, [], !!light)
        return (
            <View style={[s.fill, { backgroundColor: c.panel }]}>
                <App />
                <T color={c.sub} kind="sub" center>
                    Silent sample call
                </T>
            </View>
        )
    }
}
