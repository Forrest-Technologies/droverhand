import React from 'react'
import { View } from 'react-native'
import type { Bot } from './client'
import { Face, T, s } from './ui'

// Show the actual static poses for this drawing. No simulated run or call.
export default function Expressions({ bot }: { bot: Bot }) {
    const character = {
        id: bot.id,
        name: bot.name,
        handle: bot.handle,
        status: bot.status,
        model: bot.model,
    }
    return (
        <View style={s.group}>
            <T kind="name">Sample expressions</T>
            <View style={[s.row, { flexWrap: 'wrap', justifyContent: 'space-around' }]}>
                {(['Thinking', 'Writing', 'Talking'] as const).map((pose) => (
                    <View key={pose} style={s.center}>
                        <Face bot={character} pose={pose} size={54} />
                        <T kind="sub">{pose}</T>
                    </View>
                ))}
            </View>
        </View>
    )
}
