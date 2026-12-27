import { Pending } from './Feedback'
import React, { useState } from 'react'
import { View } from 'react-native'
import {
    type ModelCatalogEntry,
    modelVoiceFlagFields,
    modelPriceOverrideFields,
    reasoningEffortLevels,
} from './catalogSettings'
import { abilityLabels, embeddingsHelp, modelChange, modelDraft, priceLabels, voiceLabels } from './modelCatalog'
import { Button, Input, Problem, SettingSwitch, T, s } from './ui'
import { useTheme } from './theme'

export type Section = 'capabilities' | 'pricing' | 'voice' | 'reset'
const titles = {
    capabilities: 'Edit capabilities',
    pricing: 'Edit pricing',
    voice: 'Edit voice',
    reset: 'Reset overrides?',
}

export default function ModelSettingsForm({
    section,
    entry,
    busy,
    compatible,
    embeds,
    save,
    problem,
    reload,
}: {
    section: Section
    entry: ModelCatalogEntry
    busy: boolean
    compatible: boolean
    embeds: boolean
    save: (action: string, args: Record<string, unknown>) => void
    problem: string
    reload: () => void
}) {
    const c = useTheme()
    const [draft, setDraft] = useState(() => modelDraft(entry))
    const { capabilities, pricing, voice } = draft
    const [error, report] = useState('')
    function update(next: typeof draft) {
        report('')
        setDraft(next)
    }
    const efforts = capabilities.reasoningEfforts ?? []
    function submit() {
        if (section === 'reset') return save('clearModelSettings', {})
        try {
            const change = modelChange(entry, draft, compatible)
            if (!change) return report('Change a setting before saving.')
            report('')
            save(change.action, change.args)
        } catch (error) {
            if (error instanceof Error) report(error.message)
        }
    }
    return (
        <>
            <T kind="title">{titles[section]}</T>
            {section === 'reset' ? (
                <T>
                    Restore provider capabilities and pricing for {entry.displayName} across this space? Voice
                    settings and favorites stay as they are.
                    {entry.operatorSet.includes('embeddings') && ' This model stops making embeddings.'}
                </T>
            ) : section === 'voice' ? (
                <>
                    <T>Choose what this model can do for the space.</T>
                    {modelVoiceFlagFields.map((key) => (
                        <View key={key} style={s.row}>
                            <View style={s.fill}>
                                <T>{voiceLabels[key]}</T>
                            </View>
                            <SettingSwitch
                                accessibilityLabel={voiceLabels[key]}
                                disabled={busy}
                                value={voice[key] ?? entry.capabilities[key]}
                                onValueChange={(value) => update({ ...draft, voice: { ...voice, [key]: value } })}
                            />
                        </View>
                    ))}
                </>
            ) : section === 'pricing' ? (
                <>
                    <T>
                        Set the cost per million tokens for this space. Leave a price blank to use the provider’s
                        rate in the same currency.
                    </T>
                    <View>
                        <T>Currency</T>
                        <Input
                            label="Currency"
                            value={pricing.currency ?? ''}
                            autoCapitalize="characters"
                            editable={!busy}
                            onChangeText={(currency) => update({ ...draft, pricing: { ...pricing, currency } })}
                        />
                    </View>
                    {modelPriceOverrideFields.map((key) => (
                        <View key={key}>
                            <T>{priceLabels[key]}</T>
                            <Input
                                label={priceLabels[key] + ' price'}
                                value={String(pricing[key] ?? '')}
                                placeholder={
                                    entry.operatorSet.includes(key)
                                        ? 'Provider rate'
                                        : String(entry.price[key] ?? 'Unknown')
                                }
                                keyboardType="decimal-pad"
                                editable={!busy}
                                onChangeText={(value) =>
                                    update({ ...draft, pricing: { ...pricing, [key]: value } })
                                }
                            />
                        </View>
                    ))}
                </>
            ) : (
                <>
                    <T>Override capabilities for this space. Leave token limits blank to use provider values.</T>
                    {(['contextSize', 'maxOutputSize'] as const).map((key) => (
                        <View key={key}>
                            <T>{abilityLabels[key]} in tokens</T>
                            <Input
                                label={abilityLabels[key]}
                                value={String(capabilities[key] ?? '')}
                                placeholder={
                                    entry.operatorSet.includes(key)
                                        ? 'Provider limit'
                                        : String(entry.capabilities[key] ?? 'Unknown')
                                }
                                keyboardType="number-pad"
                                editable={!busy}
                                onChangeText={(value) =>
                                    update({ ...draft, capabilities: { ...capabilities, [key]: value } })
                                }
                            />
                        </View>
                    ))}
                    {(['toolCalling', 'vision', 'structuredOutput', 'imageGeneration', 'reasoning'] as const).map(
                        (key) => (
                            <View key={key}>
                                <T>{abilityLabels[key]}</T>
                                {!entry.operatorSet.includes(key) && (
                                    <T kind="sub">
                                        {entry.capabilities[key] ? 'On by default' : 'Off by default'}
                                    </T>
                                )}
                                <View style={[s.row, { flexWrap: 'wrap' }]}>
                                    {([null, false, true] as const).map((value) => {
                                        const label = value === null ? 'Provider' : value ? 'Yes' : 'No'
                                        return (
                                            <Button
                                                key={label}
                                                title={abilityLabels[key] + ', ' + label}
                                                active={capabilities[key] === value}
                                                disabled={busy}
                                                press={() =>
                                                    update({
                                                        ...draft,
                                                        capabilities: {
                                                            ...capabilities,
                                                            [key]: value,
                                                            ...(key === 'reasoning' && value === false
                                                                ? { reasoningEfforts: null }
                                                                : {}),
                                                        },
                                                    })
                                                }
                                            >
                                                <T color={capabilities[key] === value ? c.intent : c.ink}>
                                                    {label}
                                                </T>
                                            </Button>
                                        )
                                    })}
                                </View>
                            </View>
                        ),
                    )}
                    {(capabilities.reasoning ?? entry.capabilities.reasoning) && (
                        <>
                            <T>Effort levels</T>
                            <T kind="sub">Deselect all to use the provider’s levels.</T>
                            <View style={[s.row, { flexWrap: 'wrap' }]}>
                                {reasoningEffortLevels.map((level) => (
                                    <Button
                                        key={level}
                                        title={level}
                                        active={efforts.includes(level)}
                                        disabled={busy}
                                        press={() =>
                                            update({
                                                ...draft,
                                                capabilities: {
                                                    ...capabilities,
                                                    reasoningEfforts: reasoningEffortLevels.filter((item) =>
                                                        item === level
                                                            ? !efforts.includes(item)
                                                            : efforts.includes(item),
                                                    ),
                                                },
                                            })
                                        }
                                    />
                                ))}
                            </View>
                        </>
                    )}
                    {embeds && (
                        <View>
                            <View style={s.row}>
                                <View style={s.fill}><T>{abilityLabels.embeddings}</T></View>
                                <SettingSwitch
                                    accessibilityLabel={abilityLabels.embeddings}
                                    disabled={busy}
                                    value={capabilities.embeddings === true}
                                    onValueChange={(on) => update({
                                        ...draft, capabilities: { ...capabilities, embeddings: on || null },
                                    })}
                                />
                            </View>
                            <T kind="sub">{embeddingsHelp}</T>
                        </View>
                    )}
                </>
            )}
            {!!(error || problem) && <Problem text={error || problem} />}
            {busy && <Pending />}
            <Button
                title={busy ? 'Saving…' : section === 'reset' ? 'Confirm reset' : 'Save changes'}
                primary
                disabled={busy}
                press={submit}
            />
            {!!problem && <Button title="Discard and reload" disabled={busy} press={reload} />}
        </>
    )
}
