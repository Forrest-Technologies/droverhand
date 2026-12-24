import { ScreenModal, useSettings } from './ScreenNavigation'
import React, { useRef, useState } from 'react'
import { Keyboard, SafeAreaView, ScrollView, View } from 'react-native'
import {
    botDefaultsSettings, BotDefaultsUnconfirmed, StaleBotDefaults,
    type BotDefaultsChange, type BotDefaultsPreview, type BotDefaultsSetting, type BotDefaultsState,
} from './botDefaults'
import { changedDefaults, defaultsForm, editedFields, type DefaultsForm } from './botDefaultsForm'
import { DefaultsFields, describe, summary, titles } from './BotDefaultsFields'
import { failure, type Connection, type Request } from './client'
import { useOptions } from './EditorChoices'
import { useTheme } from './theme'
import { Button, Problem, Row, T, s } from './ui'

type Props = { request: Request; space: string; manage: boolean }

export default function BotDefaultsSettings(props: Props) {
    const { panel, choose: selectPanel } = useSettings()
    return (
        <>
            <Row title="Bot defaults" detail={'New bots in ' + props.space} press={() => selectPanel('defaults')} />
            {panel === 'defaults' && <Editor {...props} close={() => selectPanel()} />}
        </>
    )
}

type Review = { preview: BotDefaultsPreview; apply?: BotDefaultsSetting; changed?: boolean }

function Editor({ request, space, manage, close }: Props & { close: () => void }) {
    const c = useTheme()
    const read = useOptions<BotDefaultsState>(request, 'botDefaults', {})
    const [updated, update] = useState<BotDefaultsState>()
    const [draft, setDraft] = useState<DefaultsForm>()
    const [setting, select] = useState<BotDefaultsSetting>()
    const [review, showReview] = useState<Review>()
    const [stale, conflict] = useState<StaleBotDefaults>()
    const [discard, ask] = useState(false)
    const [problem, report] = useState('')
    const [notice, announce] = useState('')
    const [working, work] = useState('')
    const pending = useRef(false)
    const state = updated ?? read.data
    const previous = state?.defaults
    const form = draft ?? (previous && defaultsForm(previous))
    const edits = previous && form ? changedDefaults(previous, form) : {}
    const dirty = manage && Object.keys(edits).length > 0

    const needsNames = setting === 'model' || previous?.modelConnectionId || form?.modelConnectionId ||
        previous?.voice || edits.voice || stale
    const connections = useOptions<Connection[]>(request, 'connections', needsNames ? {} : null)
    const names = connections.data ?? []

    function back() {
        if (pending.current) return
        if (discard) ask(false)
        else if (review) showReview(undefined)
        else if (stale) conflict(undefined)
        else if (setting) select(undefined)
        else if (dirty) ask(true)
        else close()
        report('')
    }

    function reset(value: BotDefaultsState) {
        update(value)
        setDraft(undefined)
        select(undefined)
        conflict(undefined)
    }

    async function run(apply?: BotDefaultsSetting, confirmed?: BotDefaultsPreview) {
        if (!manage || !previous || pending.current || (apply ? dirty : !dirty)) return
        pending.current = true
        Keyboard.dismiss()
        report('')
        announce('')
        work(!confirmed ? 'Checking affected bots…' : apply ? 'Updating bots…' : 'Saving defaults…')
        showReview(undefined)
        try {
            if (!confirmed) {
                const preview = apply
                    ? await request<BotDefaultsPreview>('previewBotDefaults', { setting: apply })
                    : await request<BotDefaultsPreview>('previewBotDefaultsSave', { previous, edits })
                showReview({ preview, apply })
            } else {
                const confirmation = { confirmed: true, fingerprint: confirmed.fingerprint }
                if (apply) {
                    const changes = await request<BotDefaultsChange[]>('applyBotDefaults', {
                        setting: apply, ...confirmation,
                    })
                    announce(changes.length === 1 ? 'Updated 1 bot.' : `Updated ${changes.length} bots.`)
                    select(undefined)
                } else {
                    reset(await request<BotDefaultsState>('setBotDefaults', { previous, edits, ...confirmation }))
                    announce('Bot defaults saved.')
                }
            }
        } catch (error) {
            if (error instanceof StaleBotDefaults) conflict(error)
            else if (error instanceof BotDefaultsUnconfirmed) showReview({ preview: error.preview, apply, changed: true })
            else report(failure(error))
        } finally {
            pending.current = false
            work('')
        }
    }

    function content() {
        if (read.loading) return <T>Loading bot defaults…</T>
        if (!form || !state) return read.notice
        if (working) return <View accessibilityLiveRegion="polite"><T>{working}</T></View>
        if (discard) return (
            <>
                <T kind="name">Discard unsaved changes?</T>
                <Button title="Keep editing" press={back} />
                <Button title="Discard changes" press={close}><T color={c.error}>Discard changes</T></Button>
            </>
        )
        if (manage && stale) return (
            <>
                <Problem text={stale.message} />
                <Comparison
                    before={defaultsForm(stale.current.defaults)} after={form} fields={stale.fields} names={names}
                />
                <Button title="Back to edits" press={back} />
                <Button title="Discard edits and reload" press={() => reset(stale.current)}>
                    <T color={c.error}>Discard edits and reload</T>
                </Button>
            </>
        )
        if (manage && review) return (
            <>
                {review.changed && <Problem text="The list changed. Review it again before confirming." />}
                {review.apply ? <T kind="name">Apply to all bots — {titles[review.apply]}</T> : (
                    <Comparison
                        before={defaultsForm(state.defaults)} after={form} fields={editedFields(edits)} names={names}
                    />
                )}
                <Impact review={review} confirm={() => run(review.apply, review.preview)} />
            </>
        )
        if (manage && setting) return (
            <>
                <DefaultsFields
                    setting={setting}
                    form={form}
                    state={state}
                    request={request}
                    connections={connections}
                    edit={patch => {
                        report('')
                        setDraft({ ...form, ...patch })
                    }}
                />
                {!dirty && (setting !== 'model' || form.modelConnectionId) && (
                    <View style={s.group}>
                        <T kind="name">Existing bots</T>
                        <T kind="sub">Review which bots would switch to this saved setting.</T>
                        <Button title="Preview for all bots" press={() => run(setting)} />
                    </View>
                )}
            </>
        )
        return (
            <>
                <T>New bots start with these settings. Locks also limit existing bots.</T>
                {!manage && <T kind="sub">Only space owners and admins can change these defaults.</T>}
                {botDefaultsSettings.map(key => {
                    const details = (
                        <View style={s.group}>
                            <T kind="name">{titles[key]}</T>
                            <T kind="sub" lines={key === 'model' ? 2 : undefined}>{summary(key, form, names)}</T>
                        </View>
                    )
                    return manage ? (
                        <Button
                            key={key}
                            title={titles[key]}
                            style={[s.item, { backgroundColor: c.panel }]}
                            press={() => {
                                announce('')
                                report('')
                                select(key)
                            }}
                        >
                            <View style={s.fill}>{details}</View>
                            <T color={c.intent}>Change</T>
                        </Button>
                    ) : <View key={key}>{details}</View>
                })}
            </>
        )
    }

    const nested = !!(review || setting)
    const screen = working || (discard ? 'discard' : stale ? 'stale' : review ? 'review' : setting ?? 'list')
    return (
        <ScreenModal
            visible
            accessibilityLabel="Bot defaults"
            supportedOrientations={['portrait', 'landscape']}
            onRequestClose={back}
        >
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                <View style={[s.bar, { borderColor: c.line }]}>
                    {!discard && !stale && (
                        <Button
                            title={nested ? 'Back' : 'Close bot defaults'}
                            icon={nested ? '‹' : '×'}
                            disabled={!!working}
                            press={back}
                        />
                    )}
                    <View style={s.fill}>
                        <T kind="name">{setting && !review ? titles[setting] : 'Bot defaults'}</T>
                        <T kind="sub" one>{space}</T>
                    </View>
                    {dirty && !review && !stale && !working && !discard && (
                        <Button primary title="Review changes" press={() => run()} />
                    )}
                </View>
                <ScrollView
                    key={screen}
                    contentContainerStyle={[s.page, c.settings?.page]}
                    automaticallyAdjustKeyboardInsets
                    keyboardShouldPersistTaps="handled"
                >
                    {!!problem && <Problem text={problem} />}
                    {!!notice && <View accessibilityLiveRegion="polite"><T>{notice}</T></View>}
                    {content()}
                </ScrollView>
            </SafeAreaView>
        </ScreenModal>
    )
}

function Comparison({ before, after, fields, names }: {
    before: DefaultsForm
    after: DefaultsForm
    fields: string[]
    names: Connection[]
}) {
    return fields.map(field => {
        const [label, current] = describe(before, field, names)
        const [, proposed] = describe(after, field, names)
        return (
            <View key={field} style={s.group}>
                <T kind="name">{label}</T>
                <T kind="sub" select>Current default — {current}</T>
                <T select>Your draft — {proposed}</T>
            </View>
        )
    })
}

function Impact({ review, confirm }: { review: Review; confirm: () => void }) {
    const c = useTheme()
    const { apply, preview: { changes } } = review
    return (
        <>
            <T kind="name">{apply ? 'Bots that would change' : 'Bots affected by locks'}</T>
            {!changes.length && <T>No bot settings would change.</T>}
            {changes.map(change => (
                <View key={change.botId} style={[s.panel, { backgroundColor: c.panel }]}>
                    <T kind="name">{change.botName}</T>
                    <T kind="sub">Now — {change.now}</T>
                    <T>After — {change.after}</T>
                </View>
            ))}
            {(!apply || changes.length > 0) && (
                <Button primary title={apply ? 'Confirm and apply' : 'Confirm and save'} press={confirm} />
            )}
        </>
    )
}
