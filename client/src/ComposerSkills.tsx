import React, { useEffect, useRef } from 'react'
import { AccessibilityInfo, Platform, ScrollView, View } from 'react-native'
import { Pressable } from './Pressable'
import { linux } from './hostPlatform'
import { choiceDetail, choiceLabel, type Choice } from './composerReferences'
import { layout, useTheme } from './theme'
import { Face, T, s } from './ui'

export const skillListId = 'composer-skills'
export function skillOptionId(skill: Choice) {
    return skillListId + ('handle' in skill ? '-bot-' : '-') + skill.id
}

/** The bots and skills an @ word could mean. Focus stays in the message field, which moves the highlight. */
export default function ComposerSkills({ choices, active, choose }: {
    choices: Choice[]
    active: number
    choose: (skill: Choice) => void
}) {
    const c = useTheme()
    // React Native has no listbox role. The browser needs one for the field's active option.
    const list = useRef<React.ComponentRef<typeof ScrollView>>(null)
    const rows = useRef(new Map<string, { y: number; height: number }>())
    const view = useRef({ y: 0, height: 0 })
    const current = choices[active]
    function reveal() {
        const row = current && rows.current.get(skillOptionId(current))
        if (!row || !view.current.height) return
        const { y, height } = view.current
        if (row.y < y) list.current?.scrollTo({ y: row.y, animated: false })
        else if (row.y + row.height > y + height)
            list.current?.scrollTo({ y: row.y + row.height - height, animated: false })
    }
    useEffect(reveal, [active])
    const both = choices.some(item => 'handle' in item) && choices.some(item => !('handle' in item))
    const spoken = current && choiceLabel(choices, active)
    useEffect(() => {
        // Native fields keep focus during keyboard navigation and cannot name the active option.
        if (Platform.OS !== 'web' && !linux && spoken) AccessibilityInfo.announceForAccessibility(spoken)
    }, [spoken])
    return (
        <ScrollView
            ref={list}
            nativeID={skillListId}
            {...(Platform.OS === 'web' ? { role: 'listbox' as 'list' } : {})}
            accessibilityLabel={both ? 'Bots and skills' : 'handle' in choices[0] ? 'Bots' : 'Skills'}
            keyboardShouldPersistTaps="always"
            style={{ maxHeight: s.item.minHeight * 3.5, flexGrow: 0 }}
            scrollEventThrottle={32}
            onScroll={event => { view.current.y = event.nativeEvent.contentOffset.y }}
            onLayout={event => {
                view.current.height = event.nativeEvent.layout.height
                reveal()
            }}
        >
            {choices.map((skill, index) => (
                <React.Fragment key={skillOptionId(skill)}>
                    {both && (!index || ('handle' in choices[index - 1]) !== ('handle' in skill)) &&
                        <View style={{ paddingHorizontal: layout.inset, paddingVertical: layout.small }}>
                            <T kind="sub">{'handle' in skill ? 'Bots' : 'Skills'}</T>
                        </View>}
                    <Pressable
                        nativeID={skillOptionId(skill)}
                        // These desktop hosts do not expose the option role.
                        role={Platform.OS === 'windows' || linux ? 'button' : 'option'}
                        aria-selected={index === active}
                        accessibilityLabel={choiceLabel(choices, index)}
                        {...(Platform.OS === 'web' ? { tabIndex: -1 as const } : {})}
                        onLayout={event => {
                            const { y, height } = event.nativeEvent.layout
                            rows.current.set(skillOptionId(skill), { y, height })
                            if (index === active) reveal()
                        }}
                        onPress={() => choose(skill)}
                        style={({ pressed }) => [
                            s.item,
                            { minHeight: s.button.minHeight, paddingVertical: layout.small },
                            (pressed || index === active) && { backgroundColor: c.over },
                        ]}
                    >
                        {'handle' in skill && <Face bot={skill} size={s.button.minHeight} />}
                        <View style={s.fill}>
                            <T kind="name" one>@{skill.name}</T>
                            <T kind="sub" one>{choiceDetail(skill)}</T>
                        </View>
                    </Pressable>
                </React.Fragment>
            ))}
        </ScrollView>
    )
}
