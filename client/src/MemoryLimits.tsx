import React from 'react'
import { View } from 'react-native'
import { Input, Problem, T, s } from './ui'
import { Choices } from './EditorChoices'
import {
    compactAtTokensLabel, compactionLabel, keepRecentLabel, noteLimitLabel, notesLimitLabel, searchCharactersLabel,
    searchResultsLabel,
} from './botMemory'
import {
    childrenLabel, delegationsLabel, depthLabel, stepsLabel, tokensLabel,
} from './botLimits'
import { noLimit } from './botDefinition'
import { type Fields, type SettingsDraft, type Start, runKeys } from './memoryLimitsDraft'

export type Props = {
    draft: SettingsDraft
    fields: Fields
    edit: (patch: Fields) => void
    disabled: boolean
}

export function numberField(
    { fields, edit, disabled }: Props,
    key: Exclude<keyof Fields, 'start' | 'compaction' | 'useMemoryService'>,
    label: string,
    value: string,
    placeholder: string,
    hint?: string,
) {
    return (
        <View key={key} style={s.group}>
            <T kind="name">{label}</T>
            <Input
                label={label}
                placeholder={placeholder}
                keyboardType="number-pad"
                editable={!disabled}
                value={fields[key] ?? value}
                onChangeText={text => edit({ [key]: text })}
            />
            {!!hint && <T kind="sub">{hint}</T>}
        </View>
    )
}

export function NoteLimits(props: Props) {
    const { memory, problems } = props.draft
    return (
        <>
            {numberField(props, 'maxNoteCharacters', noteLimitLabel, memory.maxNoteCharacters.text, 'Server limit')}
            {numberField(props, 'maxNotesCharacters', notesLimitLabel, memory.maxNotesCharacters.text, 'Server limit')}
        </>
    )
}

export function SearchLimits(props: Props) {
    const { maxSearchResults, maxSearchCharacters } = props.draft.memory
    if (!maxSearchResults.shown) return null
    return (
        <>
            {numberField(props, 'maxSearchResults', searchResultsLabel, maxSearchResults.text, 'Server limit')}
            {numberField(props, 'maxSearchCharacters', searchCharactersLabel, maxSearchCharacters.text, 'Server limit')}
        </>
    )
}

export function Compaction(props: Props) {
    const { draft, fields, edit, disabled } = props
    const { memory, start, threshold, problems } = draft
    const recent = memory.keepRecentMessages
    return (
        <>
            <Choices
                title={compactionLabel}
                items={memory.compaction.options}
                value={fields.compaction ?? memory.compaction.value}
                choose={compaction => edit({ compaction })}
                disabled={disabled}
            />
            <View style={s.group}>
                <Choices
                    title="Start at"
                    items={[
                        { value: 'default', label: 'Default' },
                        { value: 'percent', label: 'Percent' },
                        { value: 'tokens', label: 'Tokens' },
                    ]}
                    value={start}
                    choose={value => edit({ start: value as Start })}
                    disabled={disabled}
                />
                {start === 'default' ? (
                    <T kind="sub">Half the available context, up to 64,000 tokens.</T>
                ) : start === 'tokens' ? (
                    numberField(props, 'compactAtTokens', compactAtTokensLabel, threshold, '1 to 10,000,000')
                ) : (
                    numberField(props, 'compactAtPercent', 'Percent of available context', threshold, '1 to 100')
                )}
                {!problems.compaction && !!memory.compactAt.hint && <T kind="sub">{memory.compactAt.hint}</T>}
            </View>
            {numberField(props, 'keepRecentMessages', keepRecentLabel, recent.text, 'Default — ' + recent.placeholder)}
            {problems.compaction && <Problem text={problems.compaction} />}
            <T kind="sub">This changes what the model reads. Your conversation stays intact.</T>
        </>
    )
}

const runLabels = {
    maxSteps: stepsLabel,
    maxTokens: tokensLabel,
    maxDelegations: delegationsLabel,
    maxJudgedChecks: 'Judged rule checks',
}

export function RunLimits(props: Props) {
    const { limits, bounds, locks, problems } = props.draft
    return (
        <>
            <T kind="sub">Clear a field to use the space limit for each run.</T>
            {runKeys.every(key => bounds[key] === undefined) && (
                <T kind="sub">Space limits are unavailable. The server checks them when you save.</T>
            )}
            {runKeys.map(key => {
                const field = limits[key]
                const cap = bounds[key]
                const locked = locks && !locks.limitsChangeable && locks[key] != null && locks[key] === cap
                const hint = cap === undefined
                    ? undefined
                    : locked ? 'Locked maximum — ' + field.placeholder
                    : cap === noLimit ? 'No space limit' : 'Space maximum — ' + field.placeholder
                const inherited = (props.fields[key] ?? field.text) === ''
                return numberField(props, key, runLabels[key], field.text, hint ?? 'Space limit', inherited ? undefined : hint)
            })}
            <T kind="sub">After this many checks by a decision model, judged rules count as unsure.</T>
            {problems.runs && <Problem text={problems.runs} />}
        </>
    )
}

export function BuildLimits(props: Props) {
    const { limits, problems } = props.draft
    return (
        <>
            <T kind="sub">Clear a build limit to follow the space and team limits. Zero blocks new direct reports or further levels.</T>
            {numberField(props, 'maxChildren', childrenLabel, limits.maxChildren.text, limits.maxChildren.placeholder)}
            {numberField(props, 'maxDepthBelow', depthLabel, limits.maxDepthBelow.text, limits.maxDepthBelow.placeholder)}
            {problems.team && <Problem text={problems.team} />}
        </>
    )
}
