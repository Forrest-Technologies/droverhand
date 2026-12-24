import React from 'react'
import { View } from 'react-native'
import { skillReviewMinutesLabel, skillReviewTurnsLabel } from './botMemory'
import type { Request } from './client'
import { useOptions } from './EditorChoices'
import { numberField, type Props } from './MemoryLimits'
import type { SkillLibrary } from './skills'
import { Button, T, s } from './ui'

/** When a bot looks back at a quiet conversation for a skill to fix. The space decides whether it may. */
export default function SkillReviewSettings({ request, manageSkills, ...controls }: Props & {
    request: Request
    manageSkills: () => void
}) {
    const { data: space } = useOptions<SkillLibrary>(request, 'skills', {})
    const { skillReviewMinutes, skillReviewTurns } = controls.draft.memory
    if (!skillReviewMinutes.shown) return null
    const off = space && !(space.botsMayPropose && space.botsMayProposeAllowed)
    return <>
        <View>
            <T kind="name">Skill reviews</T>
            <T kind="sub">
                After a private conversation goes quiet, this bot looks back at the skills it used and can propose a fix or a new
                skill. An owner or admin approves the exact words.
            </T>
            {off && <T kind="sub">
                Reviews are off because this {space.botsMayProposeAllowed ? 'space' : 'server'} does not let bots propose skills.
            </T>}
            {off && space.botsMayProposeAllowed && <Button title="Manage skills" press={manageSkills}
                style={{ alignSelf: 'flex-start', paddingHorizontal: 0 }} />}
        </View>
        {numberField(controls, 'skillReviewMinutes', skillReviewMinutesLabel, skillReviewMinutes.text, 'Default — 10')}
        {numberField(controls, 'skillReviewTurns', skillReviewTurnsLabel, skillReviewTurns.text, 'Default — 6')}
    </>
}
