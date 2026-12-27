import { Pending } from './Feedback'
import React, { useRef, useState } from 'react'
import { ScrollView, View } from 'react-native'
import { failure, type Connection, type Request } from './client'
import type { ModelInfo } from './catalog'
import {
    modelAbilityOverrideFields,
    modelPriceOverrideFields,
    modelVoiceFlagFields,
    type ModelCatalogEntry,
} from './catalogSettings'
import { abilityLabels, canReset, makesEmbeddings, priceLabels, voiceLabels } from './modelCatalog'
import { useOptions } from './EditorChoices'
import { Favorite, type useFavorites } from './ModelList'
import ModelSettingsForm, { type Section } from './ModelSettingsForm'
import { Button, Problem, T, s } from './ui'
import { useTheme } from './theme'

function Fact({
    label,
    value,
    custom,
}: {
    label: string
    value: number | string | boolean | string[] | null
    custom?: boolean
}) {
    const c = useTheme()
    const text =
        typeof value === 'boolean'
            ? value
                ? 'Yes'
                : 'No'
            : Array.isArray(value)
              ? value.join(', ') || 'None'
              : (value ?? 'Unknown')
    return (
        <View style={s.row}>
            <View style={s.fill}>
                <T kind="sub">{label}</T>
                {custom && (
                    <T kind="sub" color={c.intent}>
                        Override
                    </T>
                )}
            </View>
            <View style={{ flexShrink: 1, maxWidth: '50%' }}>
                <T>{text}</T>
            </View>
        </View>
    )
}

export default function ModelDetail({
    request,
    connection,
    item,
    favorites,
    manage,
    back,
    changed,
}: {
    request: Request
    connection: Connection
    item: ModelInfo
    favorites: ReturnType<typeof useFavorites>
    manage: boolean
    back: () => void
    changed: () => void
}) {
    const c = useTheme()
    const catalog = useOptions<ModelCatalogEntry>(request, 'catalog', {
        connection: connection.id,
        detail: item.model,
    })
    const [saved, setSaved] = useState<ModelCatalogEntry>()
    const entry = saved ?? catalog.data
    const [section, edit] = useState<Section>()
    const [problem, report] = useState('')
    const [message, notify] = useState('')
    const [busy, work] = useState(false)
    const pending = useRef(false)
    const needsRefresh = useRef(false)
    const column = { flexBasis: s.rail.width, flexGrow: 1, flexShrink: 1 }
    const compatible = connection.kind === 'openai_compatible'
    const custom = (key: string) => entry?.operatorSet.includes(key)

    function open(next?: Section) {
        edit(next)
        report('')
        notify('')
    }
    function reload() {
        open()
        setSaved(undefined)
        catalog.refresh()
        needsRefresh.current = true
    }
    function close() {
        if (section) return open()
        if (needsRefresh.current) changed()
        back()
    }
    async function save(action: string, args: Record<string, unknown>) {
        if (pending.current || !manage || !entry) return
        pending.current = true
        work(true)
        report('')
        try {
            const response = await request<ModelCatalogEntry | undefined>(action, {
                connection: connection.id,
                model: entry.model,
                previous: entry,
                ...args,
            })
            if (action === 'clearModelSettings') {
                reload()
                notify('Overrides reset.')
            } else {
                if (!response || response.model !== entry.model)
                    throw new Error('Reload to check the saved model.')
                setSaved(response)
                needsRefresh.current = true
                open()
                notify('Changes saved.')
            }
        } catch (error) {
            report(failure(error))
        } finally {
            pending.current = false
            work(false)
        }
    }
    function heading(title: string, target: Section, editable = true) {
        return (
            <View style={s.row}>
                <View style={s.fill}>
                    <T kind="name">{title}</T>
                </View>
                {manage && editable && (
                    <Button title={'Edit ' + target} press={() => open(target)}>
                        <T color={c.intent}>Edit</T>
                    </Button>
                )}
            </View>
        )
    }
    return (
        <View style={s.fill}>
            <View style={[s.bar, { borderColor: c.line }]}>
                <Button
                    title={section ? 'Cancel' : 'Back to catalog'}
                    icon={section ? undefined : '‹'}
                    disabled={busy}
                    press={close}
                />
                <View style={s.fill}>
                    <T kind="name" one>
                        {connection.name}
                    </T>
                    <T kind="sub" one>
                        {section ? item.displayName : 'Model details'}
                    </T>
                </View>
                {!section && <Button title="Reload model" icon="↻" press={reload} disabled={catalog.loading} />}
            </View>
            <ScrollView key={section} contentContainerStyle={[s.page, c.settings?.page]} keyboardShouldPersistTaps="handled">
                {!!message && (
                    <View accessibilityLiveRegion="polite">
                        <T color={c.live}>{message}</T>
                    </View>
                )}
                {!entry ? (
                    catalog.loading ? (
                        <Pending>Loading model details…</Pending>
                    ) : (
                        catalog.notice
                    )
                ) : section && manage ? (
                    <ModelSettingsForm {...{ section, entry, busy, compatible, embeds: makesEmbeddings(connection.kind), save, problem, reload }} />
                ) : (
                    <>
                        <View style={s.row}>
                            <View style={s.fill}>
                                <T kind="title" lines={2}>
                                    {entry.displayName}
                                </T>
                                {entry.displayName !== entry.model && (
                                    <T kind="mono" select one>
                                        {entry.model}
                                    </T>
                                )}
                            </View>
                            <Favorite item={item} favorites={favorites} />
                        </View>
                        {favorites.notice}
                        {favorites.problem?.model === item.model && <Problem text={favorites.problem.text} />}
                        <View style={[s.row, { flexWrap: 'wrap' }]}>
                            <T color={entry.state === 'available' ? c.live : c.sub}>
                                {entry.state.charAt(0).toUpperCase() + entry.state.slice(1).replaceAll('_', ' ')}
                            </T>
                            <T kind="sub">Last seen {new Date(entry.lastSeenAt).toLocaleString()}</T>
                        </View>
                        {!!entry.privacyMode && <T>Privacy mode is {entry.privacyMode}</T>}
                        <View style={[s.row, { flexWrap: 'wrap', alignItems: 'flex-start' }]}>
                            <View style={[s.panel, column, { backgroundColor: c.panel }]}>
                                {heading('Capabilities', 'capabilities')}
                                {modelAbilityOverrideFields.filter(key => key !== 'embeddings' || makesEmbeddings(connection.kind)).map((key) => {
                                    const value = entry.capabilities[key]
                                    return (
                                        <Fact
                                            key={key}
                                            label={abilityLabels[key]}
                                            custom={custom(key)}
                                            value={
                                                typeof value === 'number'
                                                    ? value.toLocaleString() + ' tokens'
                                                    : value
                                            }
                                        />
                                    )
                                })}
                                {entry.capabilities.streaming && <Fact label="Streaming" value />}
                                {entry.capabilities.pdfInput && <Fact label="PDF files" value />}
                                {entry.capabilities.webSearch && <Fact label="Web search" value />}
                            </View>
                            <View style={[s.group, column]}>
                                <View style={[s.panel, { backgroundColor: c.panel }]}>
                                    {heading('Pricing', 'pricing')}
                                    <T kind="sub">{entry.price.currency} per million tokens</T>
                                    {modelPriceOverrideFields.map((key) => (
                                        <Fact
                                            key={key}
                                            label={priceLabels[key]}
                                            custom={custom(key)}
                                            value={entry.price[key]}
                                        />
                                    ))}
                                </View>
                                <View style={[s.panel, { backgroundColor: c.panel }]}>
                                    {heading('Voice', 'voice', compatible)}
                                    {entry.capabilities.voiceSetByOperator && (
                                        <T color={c.intent}>Set by an administrator</T>
                                    )}
                                    {modelVoiceFlagFields.map((key) => (
                                        <Fact key={key} label={voiceLabels[key]} value={entry.capabilities[key]} />
                                    ))}
                                </View>
                            </View>
                        </View>
                        {manage && canReset(entry) && (
                            <Button title="Reset overrides" press={() => open('reset')}>
                                <T color={c.error}>Reset overrides</T>
                            </Button>
                        )}
                    </>
                )}
            </ScrollView>
        </View>
    )
}
