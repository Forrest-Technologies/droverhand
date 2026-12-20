import React, { useRef, useState } from 'react'
import { Platform, View } from 'react-native'
import type { SpaceModelChoices } from './botModel'
import type { BotFallbackEdit, BotFallbackProjection, FallbackRow, ModelChainEntry } from './botModelFallbacks'
import { Choices } from './EditorChoices'
import { Button, Problem, SettingSwitch, T, s } from './ui'
import { useTheme } from './theme'

type Props = {
    projection: BotFallbackProjection
    primaryChanged: boolean
    connectionName?: string
    catalog?: SpaceModelChoices
    disabled: boolean
    refresh: () => void
    change: (edit: BotFallbackEdit | null) => void
}

export default function FallbackEditor({
    projection,
    primaryChanged,
    connectionName,
    catalog,
    disabled,
    refresh,
    change,
}: Props) {
    const c = useTheme()
    const [adding, showChoices] = useState(false)
    const { primary, inheritsSpace, inherit, rows, chain, dirty, problem } = projection
    const draft = dirty || primaryChanged
    const isPrimary = (item: { connectionId: string | null; model: string }) =>
        item.connectionId === primary.connectionId && item.model === primary.model
    const models = chain?.models ?? []
    const first = models.length && isPrimary(models[0]) ? models[0] : undefined
    const effective = first ? models.slice(1) : models
    const listedPrimary = catalog?.models.find(isPrimary)
    const retry = !catalog || !!catalog.unavailable.length
    return (
        <>
            <View style={s.row}>
                <View style={s.fill}>
                    <T kind="name">{inherit.label}</T>
                    <T kind="sub">
                        {inheritsSpace
                            ? 'Turn off to edit a copy for this bot.'
                            : 'Turn on to replace this bot’s list with the space list.'}
                    </T>
                </View>
                <SettingSwitch
                    accessibilityLabel={inherit.label}
                    value={inheritsSpace}
                    disabled={disabled}
                    onValueChange={inheritSpace => {
                        showChoices(false)
                        change({ inheritSpace })
                    }}
                />
            </View>
            {problem && <Problem text={problem} />}
            <View style={s.group} accessibilityLiveRegion="polite">
                <T kind="name">{draft ? 'Draft order' : 'Effective order'}</T>
                <View>
                    <T one>Primary — {first?.displayName || listedPrimary?.name || primary.model || 'Choose a model'}</T>
                    <T one kind="sub">{first?.connectionName || connectionName || listedPrimary?.kindName || primary.connectionId}</T>
                    {!draft && !first && <T color={c.error}>Skipped. Review the primary model.</T>}
                    {!draft && first && <ChainNotes entry={first} />}
                </View>
                {!rows.length && (
                    <T kind="sub">
                        {inheritsSpace ? 'The space has no fallback models.' : 'Only the primary model is selected.'}
                    </T>
                )}
                {/* The definition allows at most five fallbacks. A stored row can be absent from the chain. */}
                {rows.map(row => {
                    const index = effective.findIndex(item =>
                        item.connectionId === row.connectionId && item.model === row.model,
                    )
                    const entry = effective[index]
                    const order = draft ? row.index + 1 : index + 1
                    return (
                        <View key={row.key} style={{
                            borderTopColor: c.line,
                            borderTopWidth: s.bar.borderBottomWidth,
                            paddingTop: s.group.gap,
                        }}>
                            <T one>{order ? order + '. ' : ''}{row.label}</T>
                            <T one kind="sub">{row.connectionName || row.connectionId}</T>
                            {!draft && !entry && <T color={c.error}>Skipped in the effective order.</T>}
                            {!draft && entry && <ChainNotes entry={entry} />}
                            {row.canRemove && <RowActions {...{ row, change, disabled }} count={rows.length} />}
                        </View>
                    )
                })}
            </View>
            {projection.canAdd && <FallbackPicker {...{ projection, catalog, adding, showChoices, change, disabled }} />}
            {projection.listEditable && !projection.canAdd && (
                <T kind="sub">Remove a fallback to add another. The limit is {projection.maxFallbacks}.</T>
            )}
            {projection.listEditable && retry && (
                <Button title="Retry unavailable models" disabled={disabled} press={refresh} />
            )}
            {dirty && <Button title="Reset fallback changes" disabled={disabled} press={() => change(null)} />}
        </>
    )
}

function ChainNotes({ entry }: { entry: ModelChainEntry }) {
    return (
        <>
            {entry.connectionStatus !== 'ready' && <T kind="sub">Connection {entry.connectionStatus}</T>}
            {!!entry.mismatches.length && <T kind="sub">{entry.mismatches.join(' ')}</T>}
        </>
    )
}

export function FallbackPicker({ projection, catalog, adding, showChoices, change, disabled }:
    Pick<Props, 'change' | 'disabled' | 'catalog'> & {
        projection: Pick<BotFallbackProjection, 'rows' | 'choices'>
        adding: boolean
        showChoices: (value: boolean) => void
    }) {
    const available = projection.choices.filter(choice => !projection.rows.some(row => row.key === choice.value))
    return (
        <>
            {!catalog ? <T kind="sub">Couldn’t load available models.</T>
                : !available.length ? <T kind="sub">No other models are available to add.</T>
                : adding ? (
                    <>
                        <Choices
                            title="Add a fallback"
                            value=""
                            disabled={disabled}
                            items={available.map(item => ({
                                value: item.value,
                                label: item.label,
                                detail: [item.connectionName, item.label !== item.model && item.model].filter(Boolean).join(' — '),
                            }))}
                            choose={add => {
                                showChoices(false)
                                change({ add })
                            }}
                        />
                        <Button title="Cancel" disabled={disabled} press={() => showChoices(false)} />
                    </>
                ) : <Button title="Add fallback" disabled={disabled} press={() => showChoices(true)} />
            }
        </>
    )
}

export function RowActions({ row, count, change, disabled }: Pick<Props, 'change' | 'disabled'> & {
    row: FallbackRow
    count: number
}) {
    const c = useTheme()
    const up = useRef<React.ComponentRef<typeof View>>(null)
    const down = useRef<React.ComponentRef<typeof View>>(null)
    const target = [row.label, row.connectionName, 'fallback ' + (row.index + 1)].filter(Boolean).join(', ')
    function move(to: number) {
        change({ move: { from: row.index, to } })
        if (Platform.OS === 'web') {
            // Keep moving in the same direction until the opposite action is the only one left.
            const focus = to === 0 ? down : to === count - 1 ? up : to > row.index ? down : up
            requestAnimationFrame(() => focus.current?.focus())
        }
    }
    return (
        <View style={[s.row, { flexWrap: 'wrap' }]}>
            {row.canMoveUp && (
                <Button ref={up} title={'Move up ' + target} disabled={disabled} press={() => move(row.index - 1)}>
                    <T>Move up</T>
                </Button>
            )}
            {row.canMoveDown && (
                <Button ref={down} title={'Move down ' + target} disabled={disabled} press={() => move(row.index + 1)}>
                    <T>Move down</T>
                </Button>
            )}
            <Button title={'Remove ' + target} disabled={disabled} press={() => change({ remove: row.index })}>
                <T color={c.error}>Remove</T>
            </Button>
        </View>
    )
}
