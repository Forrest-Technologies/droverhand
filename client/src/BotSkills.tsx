import React from 'react'
import { View } from 'react-native'
import { failure, type Request } from './client'
import { useOptions } from './EditorChoices'
import { useServiceAction } from './ServiceScreen'
import { MissingTools, NeededKeys } from './SkillFacts'
import { skillSwitches, type BotSkills as Skills, type SkillLibrary } from './skills'
import { Button, SettingSwitch, T, s } from './ui'

/** Every skill in the space, switched on or off for one bot. Each switch saves at once. */
export default function BotSkills({ request, bot, skills, manage }: {
    request: Request
    bot: { id: string; name: string }
    skills: ReturnType<typeof useOptions<Skills>>
    manage: () => void
}) {
    const library = useOptions<SkillLibrary>(request, 'skills', {})
    const { busy, feedback, run } = useServiceAction()
    const current = skills.data ?? skills.previous
    if (!library.data || !current) return library.notice ?? skills.notice
    const { full, rows } = skillSwitches(library.data.skills, current)
    const held = new Map(current.skills.map(skill => [skill.id, skill]))
    return (
        <View style={s.group}>
            {feedback}
            {!rows.length && <T>No skills yet. A skill is a how-to you write once and give to any bot.</T>}
            {!!full && <T>{full}</T>}
            {rows.map(({ skill, on, locked }) => (
                <View key={skill.id} style={s.group}>
                    <View style={s.row}>
                        <View style={s.fill}>
                            <T kind="name" one>{skill.name}</T>
                            <T kind="sub" lines={2}>{skill.description}</T>
                        </View>
                        <SettingSwitch accessibilityLabel={skill.name + ' for ' + bot.name} value={on}
                            disabled={busy || skills.loading || locked}
                            onValueChange={next => run('Saving…', () =>
                                request('switchSkill', { bot: bot.id, skill: skill.id, on: next }), skills.refresh, failure)} />
                    </View>
                    <NeededKeys keys={held.get(skill.id)?.missingKeys ?? []} bot={bot.name} />
                    <MissingTools {...{ request, bot }} tools={held.get(skill.id)?.missingTools ?? []} refresh={skills.refresh} />
                </View>
            ))}
            <Button title="Manage skills" press={manage} style={{ alignSelf: 'flex-start' }} />
        </View>
    )
}
