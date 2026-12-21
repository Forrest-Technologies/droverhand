import React, { useState } from 'react'
import { View } from 'react-native'
import { editor, useTheme } from './theme'
import type { Bot } from './client'
import { Button, Face, T, s } from './ui'

// Show the actual static poses for this drawing. No simulated run or call.
export default function Expressions({ bot }: { bot: Bot }) {
    const c = useTheme()
    const [expanded, toggle] = useState(false)
    const character = {
        id: bot.id,
        character: bot.character,
        name: bot.name,
        handle: bot.handle,
        status: bot.status,
        model: bot.model,
    }
    return (
        <View style={s.group}>
            <Button title="Sample expressions" active={expanded} press={() => toggle(!expanded)}>
                <T color={c.intent}>Sample expressions</T>
            </Button>
            {expanded && <View style={[s.row, { flexWrap: 'wrap', justifyContent: 'space-around' }]}>
                {(['Thinking', 'Writing', 'Talking'] as const).map((pose) => (
                    <View key={pose} style={s.center}>
                        <Face bot={character} pose={pose} size={editor.profile} />
                        <T kind="sub">{pose}</T>
                    </View>
                ))}
            </View>}
        </View>
    )
}
