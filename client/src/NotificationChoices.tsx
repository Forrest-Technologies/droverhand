import React, { createContext, useContext, useEffect, useState } from 'react'
import { View } from 'react-native'
import { notificationContent } from './deviceSettings'
import { levels, readLevel, type Level } from './notificationContent'
import { Button, T, s } from './ui'
import { useTheme } from './theme'

type Choice = { level: Level; save?: (level: Level) => Promise<void> }
export const NotificationContent = createContext<Choice>({ level: 'private' })

export function useNotificationContent(address: string, user?: string): Choice {
    const [level, setLevel] = useState<Level>('private')
    const [ready, setReady] = useState(false)
    useEffect(() => {
        if (!user) return
        let active = true
        void notificationContent.read(address, user).then(value => {
            if (active) {
                setLevel(readLevel(value))
                setReady(true)
            }
        }, () => {})
        return () => { active = false }
    }, [address, user])
    if (!ready || !user) return { level }
    return { level, async save(next) {
        await notificationContent.save(address, user, next)
        setLevel(next)
    } }
}

const labels = { private: 'Private', standard: 'Standard', detailed: 'Detailed' }
const details = {
    private: 'Show only that DroverHand has an update.',
    standard: 'Show the bot and what happened, without message text.',
    detailed: 'Include a short reply or conversation detail. Others may see it on your screen.',
}

export function NotificationChoices() {
    const c = useTheme()
    const { level, save } = useContext(NotificationContent)
    const [pending, setPending] = useState(false)
    const [failed, setFailed] = useState(false)
    async function choose(next: Level) {
        if (!save || pending || next === level) return
        setPending(true)
        setFailed(false)
        try {
            await save(next)
        } catch {
            setFailed(true)
        } finally {
            setPending(false)
        }
    }
    return (
        <View style={s.group}>
            <T kind="name">Notification previews</T>
            {save ? <>
                <View style={[s.row, { flexWrap: 'wrap' }]}>
                    {levels.map(value => (
                        <Button key={value} title={labels[value]} active={level === value}
                            disabled={pending} press={() => choose(value)} />
                    ))}
                </View>
                <T kind="sub">{details[level]}</T>
            </> : <T kind="sub">Previews stay private when device storage is unavailable.</T>}
            {failed && <T color={c.error}>Couldn’t save this choice. Try again.</T>}
        </View>
    )
}
