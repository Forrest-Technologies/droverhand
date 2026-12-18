import React, { useState } from 'react'
import { View } from 'react-native'
import { useTheme } from './theme'
import { T, Button, s } from './ui'

const styles = [
    [
        'Brief',
        'Meet at the east gate at dusk. Bring a torch.',
        'Lead with the answer. Keep replies short.',
    ],
    [
        'Curious',
        'The east gate has a clear view at dusk. Shall we bring a telescope?',
        'Ask a thoughtful follow-up when it would help.',
    ],
    [
        'Warm',
        'Let’s meet at the east gate at dusk. I’ll save you a spot.',
        'Write in a warm, conversational tone.',
    ],
] as const

export default function ReplyStyle({
    portrait,
    surface,
    instructions,
    change,
    disabled,
}: {
    portrait: React.ReactNode
    surface?: string
    instructions: string
    change: (text: string) => void
    disabled: boolean
}) {
    const c = useTheme()
    const [choice, choose] = useState(0)
    const [, sample, prompt] = styles[choice]
    return (
        <View style={[s.panel, { backgroundColor: surface ?? c.panel }]}>
            <T kind="name">Try a reply style</T>
            <View style={[s.row, { flexWrap: 'wrap', gap: 4 }]}>
                {styles.map(([name], i) => (
                    <Button key={name} title={name} active={i === choice} press={() => choose(i)}>
                        <T>
                            {choice === i ? '✓ ' : ''}
                            {name}
                        </T>
                    </Button>
                ))}
            </View>
            <View style={s.row}>
                {portrait}
                <View accessibilityLiveRegion="polite" style={s.fill}>
                    <T kind="sub">Sample reply</T>
                    <T>{sample}</T>
                </View>
            </View>
            <T kind="sub">{prompt}</T>
            {instructions.includes(prompt) ? (
                <T>In instructions</T>
            ) : (
                <Button
                    title="Add to instructions"
                    disabled={disabled}
                    style={{ backgroundColor: c.card }}
                    press={() => change(instructions ? instructions + '\n' + prompt : prompt)}
                />
            )}
        </View>
    )
}
