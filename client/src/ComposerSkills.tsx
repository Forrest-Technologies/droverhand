import React, { useEffect, useRef } from 'react'
import { AccessibilityInfo, Platform, ScrollView, View } from 'react-native'
import { Pressable } from './Pressable'
import type { BotSkill } from './skills'
import { useTheme } from './theme'
import { T, s } from './ui'

export const skillListId = 'composer-skills'
export function skillOptionId(skill: BotSkill) {
    return skillListId + '-' + skill.id
}

/** The skills an @ word could mean. Focus stays in the message field, which moves the highlight. */
export default function ComposerSkills({ skills, active, choose }: {
    skills: BotSkill[]
    active: number
    choose: (skill: BotSkill) => void
}) {
    const c = useTheme()
    // React Native has no listbox role. The browser needs one for the field's active option.
    const list = useRef<React.ComponentRef<typeof ScrollView>>(null)
    const rows = useRef(new Map<string, { y: number; height: number }>())
    const view = useRef({ y: 0, height: 0 })
    const current = skills[active]
    useEffect(() => {
        const row = current && rows.current.get(current.id)
        if (!row) return
        const { y, height } = view.current
        if (row.y < y) list.current?.scrollTo({ y: row.y, animated: false })
        else if (row.y + row.height > y + height)
            list.current?.scrollTo({ y: row.y + row.height - height, animated: false })
    }, [current?.id])
    const spoken = current && `@${current.name}, ${current.description}, ${active + 1} of ${skills.length}`
    useEffect(() => {
        // The Windows field cannot name its active option, and the focus never reaches it.
        if (Platform.OS === 'windows' && spoken) AccessibilityInfo.announceForAccessibility(spoken)
    }, [spoken])
    return (
        <ScrollView
            ref={list}
            nativeID={skillListId}
            {...(Platform.OS === 'web' ? { role: 'listbox' as 'list' } : {})}
            accessibilityLabel="Skills"
            keyboardShouldPersistTaps="always"
            style={{ maxHeight: s.item.minHeight * 3.5, flexGrow: 0 }}
            scrollEventThrottle={32}
            onScroll={event => { view.current.y = event.nativeEvent.contentOffset.y }}
            onLayout={event => { view.current.height = event.nativeEvent.layout.height }}
        >
            {skills.map((skill, index) => (
                <Pressable
                    key={skill.id}
                    nativeID={skillOptionId(skill)}
                    // Windows does not know the option role and would call each row a group.
                    role={Platform.OS === 'windows' ? 'button' : 'option'}
                    aria-selected={index === active}
                    accessibilityLabel={'@' + skill.name + ', ' + skill.description}
                    {...(Platform.OS === 'web' ? { tabIndex: -1 as const } : {})}
                    onLayout={event => {
                        const { y, height } = event.nativeEvent.layout
                        rows.current.set(skill.id, { y, height })
                    }}
                    onPress={() => choose(skill)}
                    style={({ pressed }) => [
                        s.item,
                        { minHeight: s.button.minHeight, paddingVertical: 4 },
                        (pressed || index === active) && { backgroundColor: c.over },
                    ]}
                >
                    <View style={s.fill}>
                        <T kind="name" one>@{skill.name}</T>
                        <T kind="sub" one>{skill.description}</T>
                    </View>
                </Pressable>
            ))}
        </ScrollView>
    )
}
