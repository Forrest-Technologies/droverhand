import React, { useState } from 'react'
import { Platform, View } from 'react-native'
import { Field } from './AutomationControls'
import { Disclosure, FocusTarget } from './Feedback'
import SkillDifference from './SkillDifference'
import { cannotSave, cardWords, fieldLabels, referenceLine, type ProposalKind } from './skillProposals'
import { descriptionLimit, skillName, skillNeeds, type SkillFields } from './skills'
import { layout, useTheme } from './theme'
import { Button, Icon, T, s } from './ui'

type Props = {
    kind: ProposalKind
    /** Names the card for a screen reader. It keeps the proposed name while the field is edited. */
    label: string
    values: SkillFields
    before: SkillFields | null
    /** Absent for someone who can read the proposal and cannot save it. */
    edit?: (values: SkillFields) => void
    save: () => void
    decline: { title: string; press: () => void }
    busy: boolean
    feedback: React.ReactNode
    children?: React.ReactNode
}

/** A skill a bot wrote, with every word in reach before a person saves it. */
export default function SkillCard({ kind, label, values, before, edit, save, decline, busy, feedback, children }: Props) {
    const c = useTheme()
    const words = cardWords(kind)
    const needs = skillNeeds(values)
    return (
        <View role="group" accessibilityLabel={label} style={[s.panel, { backgroundColor: c.panel }]}>
            <T kind="name">{words.title}</T>
            <T kind="sub">{referenceLine}</T>
            {children}
            {(Object.keys(fieldLabels) as (keyof SkillFields)[]).map(field => (
                <View key={field} style={s.group}>
                    <CardField field={field} value={values[field]} busy={busy}
                        change={edit && (text => edit({ ...values, [field]: text }))} />
                    {before && before[field] !== values[field] && (
                        <Disclosure title="What changed" label={'What changed in ' + fieldLabels[field]}>
                            <SkillDifference before={before[field]} after={values[field]} />
                        </Disclosure>
                    )}
                </View>
            ))}
            {feedback}
            {edit ? <>
                {!!needs && <View accessibilityLiveRegion="polite"><T kind="sub">{needs}</T></View>}
                <View style={[s.row, { flexWrap: 'wrap' }]}>
                    <Button {...decline} disabled={busy} />
                    <Button title={words.save} primary disabled={busy || !!needs} press={save} />
                </View>
            </> : <T>{cannotSave}</T>}
        </View>
    )
}

function CardField({ field, value, busy, change }: {
    field: keyof SkillFields
    value: string
    busy: boolean
    change?: (text: string) => void
}) {
    const label = fieldLabels[field]
    if (!change) return (
        <View style={s.group}>
            <T kind="name">{label}</T>
            <T select>{value}</T>
        </View>
    )
    if (field === 'name') return <Field label={label} value={value} editable={!busy} autoCapitalize="none"
        autoCorrect={false} spellCheck={false} onChangeText={text => change(skillName(text))} />
    return <TextField {...{ label, value, busy, change }} most={field === 'steps' ? stepsHeight : undefined}
        maxLength={field === 'description' ? descriptionLimit : undefined} />
}

const line = s.body.lineHeight
const frame = 2 * (s.input.paddingVertical + s.input.borderWidth)
const stepsHeight = 12 * line + frame

/** Shows all of its text, up to a height where it scrolls. A browser's field does not grow by itself. */
function TextField({ label, value, busy, change, most, maxLength }: {
    label: string
    value: string
    busy: boolean
    change: (text: string) => void
    most?: number
    maxLength?: number
}) {
    const [text, measure] = useState(0)
    const height = Platform.OS === 'web' ? Math.min(text + 2 * s.input.borderWidth, most ?? Infinity) : undefined
    return <Field label={label} multiline value={value} editable={!busy} maxLength={maxLength} onChangeText={change}
        onContentSizeChange={event => measure(event.nativeEvent.contentSize.height)}
        style={{ height, minHeight: 2 * line + frame, maxHeight: most, lineHeight: line, textAlignVertical: 'top' }} />
}

export function SkillLink({ title, press }: { title: string; press: () => void }) {
    const c = useTheme()
    return (
        <Button title={title} press={press} style={[s.row, { alignSelf: 'flex-start', paddingHorizontal: 0 }]}>
            <T kind="name" color={c.intent}>{title}</T>
            <Icon name="Next" color={c.intent} size={layout.smallIcon} />
        </Button>
    )
}

/** What was decided. It takes focus after its buttons go, with room for the focus ring around the words. */
export function Outcome({ words, focus }: { words: string; focus?: boolean }) {
    const text = <T kind="name">{words}</T>
    if (!focus) return text
    return (
        <View style={{ margin: -layout.small }}>
            <FocusTarget label={words}><View style={{ padding: layout.small }}>{text}</View></FocusTarget>
        </View>
    )
}
