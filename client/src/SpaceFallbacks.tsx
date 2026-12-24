import React, { useEffect, useRef, useState } from 'react'
import { ScrollView, View } from 'react-native'
import { ConfirmationBody, actions } from './AutomationControls'
import { Pending, Recovery } from './Feedback'
import { FallbackLabel, FallbackPicker, RowActions, useFallbackDrag } from './FallbackEditor'
import type { ModelFallback } from './botDefinition'
import type { SpaceFallbackView } from './botModelFallbacksHandlers'
import {
    applySpaceFallbackEdit, projectSpaceFallbacks, sameFallbacks, StaleFallbacks, type SpaceFallbackEdit,
} from './botModelFallbacks'
import { type Request, failure } from './client'
import type { Guard } from './useEditorExit'
import { guardBrowserExit } from './bridge'
import { useTheme } from './theme'
import { Button, Problem, T, s } from './ui'

type Operation = 'load' | 'retry' | 'save'

export default function SpaceFallbacks({ request, manage, guard }: {
    request: Request
    manage: boolean
    guard: Guard
}) {
    const c = useTheme()
    const [view, setView] = useState<SpaceFallbackView>()
    const [draft, edit] = useState<ModelFallback[]>([])
    const [busy, work] = useState<Operation>()
    const [error, report] = useState('')
    const [saved, confirm] = useState(false)
    const [stale, conflict] = useState(false)
    const [adding, showChoices] = useState(false)
    const [discard, ask] = useState<() => void>()
    const pending = useRef(false)
    const projection = projectSpaceFallbacks(draft, view, view?.saved)
    const { dirty, rows, problem, memberNote } = projection
    useEffect(() => dirty ? guardBrowserExit() : undefined, [dirty])
    React.useImperativeHandle(guard, () => leave => {
        if (discard) ask(undefined)
        else if (busy !== 'save') {
            if (dirty) ask(() => leave)
            else leave()
        }
    })

    async function update(action: Operation) {
        if (pending.current || (action === 'save' && (!manage || !dirty || stale || problem))) return
        pending.current = true
        work(action)
        report('')
        confirm(false)
        showChoices(false)
        try {
            const result = action === 'save'
                ? await request<SpaceFallbackView>('saveSpaceFallbacks', { saved: view?.saved, fallbacks: draft })
                : await request<SpaceFallbackView>('spaceFallbacks')
            // A catalog retry must never silently rebase a draft on somebody else's changes.
            if (action === 'retry' && dirty && view) {
                if (!sameFallbacks(result.saved, view.saved)) throw new StaleFallbacks('space')
            } else edit(result.saved)
            setView(result)
            conflict(false)
            confirm(action === 'save')
        } catch (error) {
            if (error instanceof StaleFallbacks) conflict(true)
            else report(action === 'save'
                ? 'Couldn’t confirm the save. Your draft is here. Try saving again or reload the saved order.'
                : failure(error))
        } finally {
            pending.current = false
            work(undefined)
        }
    }
    useEffect(() => { void update('load') }, [])
    function change(value: SpaceFallbackEdit | null) {
        if (!manage || pending.current || !view) return
        edit(value ? applySpaceFallbackEdit(draft, value) : view.saved)
        showChoices(false)
        confirm(false)
        report('')
    }
    const disabled = !!busy || stale
    const drag = useFallbackDrag(rows, disabled || !manage, change)
    const retry = manage && !stale && view && (!view.spaceModels || view.spaceModels.unavailable.length > 0 ||
        (!view.connections.length && view.spaceModels.models.length > 0))
    if (discard) return (
        <ConfirmationBody title="Discard this draft?" summary="Your fallback changes haven’t been saved."
            action="Discard draft" danger busy={false} cancel={() => ask(undefined)}
            confirm={() => {
                ask(undefined)
                discard()
            }} />
    )
    return (
        <ScrollView contentContainerStyle={[s.page, c.settings?.page]} keyboardShouldPersistTaps="handled">
            <T>Bots that follow this space’s list use these models in order after their primary model.</T>
            {!manage && <T kind="sub">{memberNote}</T>}
            {(busy || saved || error || stale) && <View accessibilityLiveRegion="polite">
                {busy && <Pending>{busy === 'save' ? 'Saving order…' : 'Loading fallback models…'}</Pending>}
                {saved && <T color={c.success}>Fallback order saved.</T>}
                {!!error && <Recovery text={error} action={view ? undefined : {
                    title: 'Try again', press: () => update('load'),
                }} />}
                {stale && <Recovery text="Someone changed the space list. Reload the saved order before editing again." />}
            </View>}
            {view && <>
                <View style={[s.panel, { backgroundColor: c.panel }]} accessibilityLiveRegion="polite">
                    <T kind="name">{dirty ? 'Draft order' : 'Saved order'}</T>
                    {!rows.length && <T kind="sub">No fallback models. Bots using this list have only their primary model.</T>}
                    {rows.map(row => (
                        <View key={row.key} onLayout={drag.layout(row)} style={{
                            borderTopColor: c.line, borderTopWidth: s.bar.borderBottomWidth, paddingTop: s.group.gap,
                        }}>
                            <FallbackLabel row={row} order={row.index + 1} drag={drag} />
                            {manage && !stale && <RowActions {...{ row, change, disabled }} count={rows.length} />}
                        </View>
                    ))}
                </View>
                {manage && !stale && <>
                    {problem && <Problem text={problem} />}
                    {projection.canAdd ? (
                        <FallbackPicker {...{ projection, adding, showChoices, change, disabled }} catalog={view.spaceModels} />
                    ) : <T kind="sub">Remove a model to add another. The limit is {projection.maxFallbacks}.</T>}
                    {retry &&
                        <Button title="Retry unavailable models" disabled={disabled} press={() => update('retry')} />}
                </>}
                <View style={actions}>
                    {dirty && !stale && <>
                        <Button title="Reset changes" disabled={disabled} press={() => change(null)} />
                        <Button title="Save order" primary disabled={disabled || !!problem} press={() => update('save')} />
                    </>}
                    {((!dirty && !retry) || stale || !!error) && <Button title="Reload saved order" disabled={!!busy}
                        press={() => dirty ? ask(() => () => update('load')) : update('load')} />}
                </View>
            </>}
        </ScrollView>
    )
}
