import SectionPane from './SectionPane'
import React, { useEffect, useRef, useState } from 'react'
import { ScrollView, View } from 'react-native'
import type { Request } from './client'
import { useTheme } from './theme'
import { Button, Problem, T, s } from './ui'

export type ServiceProps = {
    request: Request
    space: string
    manage: boolean
    tabs: React.ReactNode
}

export function ServiceScreen({ space, tabs, title, back, backTitle = 'Back to connections', refresh, refreshTitle = 'Reload saved connections', busy, columns, children }: {
    space: string
    tabs?: React.ReactNode
    title?: string
    back?: () => void
    backTitle?: string
    refresh?: () => void
    refreshTitle?: string
    /** Holds back a reload while a request is under way. */
    busy?: boolean
    columns?: boolean
    children: React.ReactNode
}) {
    const c = useTheme()
    return (
        <View style={s.fill}>
            <View style={[s.bar, { borderColor: c.line }]}>
                {back && <Button title={backTitle} icon="‹" press={back} />}
                <View style={s.fill}>
                    <T kind={title ? c.settings ? 'chatName' : 'name' : 'title'} one>{title ?? 'Connections'}</T>
                    <T kind="sub" one>{space}</T>
                </View>
                {refresh && <Button title={refreshTitle} icon="↻" disabled={busy} press={refresh} />}
            </View>
            <SectionPane tabs={tabs}>
                <ScrollView key={title} contentContainerStyle={[s.page, c.settings?.page,
                    columns && c.settings && { maxWidth: c.settings.workspace }]} keyboardShouldPersistTaps="handled">
                    {children}
                </ScrollView>
            </SectionPane>
        </View>
    )
}

// Only the screen that started a request may act on the answer, even after leaving and reopening it.
export function useServiceAction() {
    const [busy, work] = useState('')
    const [problem, report] = useState('')
    const pending = useRef(false)
    const active = useRef(false)
    useEffect(() => {
        active.current = true
        return () => { active.current = false }
    }, [])

    async function run<T>(progress: string, send: () => Promise<T>, accept: (value: T) => void,
        error: string | ((reason: unknown) => string)) {
        if (pending.current) return
        pending.current = true
        report('')
        work(progress)
        try {
            const result = await send()
            if (active.current) accept(result)
        } catch (reason) {
            if (active.current) report(typeof error === 'string' ? error : error(reason))
        } finally {
            pending.current = false
            if (active.current) work('')
        }
    }

    const feedback = busy ? <View accessibilityLiveRegion="polite"><T>{busy}</T></View>
        : problem ? <Problem text={problem} /> : null
    return { busy: !!busy, feedback, run, report, active }
}

export function RemoveService({ title, warning, remove, disabled }: {
    title: string
    warning: string
    remove: () => void
    disabled: boolean
}) {
    const c = useTheme()
    const [confirm, ask] = useState(false)
    const label = confirm ? 'Confirm removal' : title
    return (
        <View style={s.group}>
            {confirm && <>
                <T>{warning}</T>
                <Button title="Cancel" disabled={disabled} press={() => ask(false)} />
            </>}
            <Button title={label} disabled={disabled} press={() => {
                ask(!confirm)
                if (confirm) remove()
            }}>
                <T color={c.error}>{label}</T>
            </Button>
        </View>
    )
}
