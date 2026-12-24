import React from 'react'
import { View } from 'react-native'
import { useTheme } from './theme'
import { T, s } from './ui'

/** The words before and after a change, each under its label. Every skill screen shows a change this way. */
export default function SkillDifference({ before, after, mono }: { before: string; after: string; mono?: boolean }) {
    const c = useTheme()
    return (
        <View style={s.group}>
            {Object.entries({ Before: before, After: after }).map(([label, text]) => (
                <View key={label} role="group" accessibilityLabel={label} style={s.group}>
                    <T kind="sub">{label}</T>
                    <View style={[s.panel, { backgroundColor: c.card }]}>
                        <T select kind={mono ? 'mono' : 'body'}>{text}</T>
                    </View>
                </View>
            ))}
        </View>
    )
}
