import { Inspector } from './ScreenNavigation'
import { focusControl, Pending } from './Feedback'
import React, { useState } from 'react'
import { SafeAreaView, ScrollView, View, useWindowDimensions } from 'react-native'
import { Button, Icon, Input, Problem, T, s } from './ui'
import { feedback, useTheme } from './theme'
import { Choices, type Option } from './EditorChoices'
import { useEditorExit, type Guard } from './useEditorExit'
import type { Request } from './client'

export const actions = [s.row, { flexWrap: 'wrap' as const }]

export type Review = {
    title: string
    summary: string
    action: string
    danger?: boolean
    save: () => Promise<string>
}

export type EditorProps = {
    bot: string
    name: string
    select: (id: string) => void
    request: Request
    guard: Guard
    busy: boolean
    cancel: () => void
    review: (value: Review) => void
}

export function useDraftExit({ guard, busy, cancel }: Pick<EditorProps, 'guard' | 'busy' | 'cancel'>, dirty: boolean) {
    const [asking, ask] = useState(false)
    const { leave, discard } = useEditorExit(guard, dirty, busy, cancel, () => ask(true))
    return {
        close: () => leave(),
        prompt: asking && (
            <Confirmation
                title="Discard this draft?"
                summary="Your edits haven’t been saved."
                action="Discard draft"
                danger
                busy={false}
                confirm={discard}
                cancel={() => ask(false)}
            />
        ),
    }
}

type ConfirmationProps = Omit<Review, 'save'> & {
    /** The words of the button that changes nothing. */
    keep?: string
    children?: React.ReactNode
    confirm: () => void
    cancel: () => void
    busy: boolean
    error?: string
}

export function DiscardChanges({ stay, discard, children }: {
    stay: () => void
    discard: () => void
    children: string
}) {
    const keep = React.useRef<React.ComponentRef<typeof View>>(null)
    React.useEffect(() => focusControl(keep.current), [])
    return (
        <ScrollView contentContainerStyle={s.page}>
            <T kind="title">Discard changes?</T>
            <T>{children}</T>
            <Button ref={keep} title="Keep editing" primary press={stay} />
            <Button title="Discard changes" press={discard} />
        </ScrollView>
    )
}

export function Confirmation(props: ConfirmationProps) {
    const c = useTheme()
    return (
        <Inspector
            accessibilityLabel={props.title}
            visible
            onRequestClose={() => {
                if (!props.busy) props.cancel()
            }}
        >
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                <ConfirmationBody {...props} />
            </SafeAreaView>
        </Inspector>
    )
}

export function ConfirmationBody({
    title,
    summary,
    action,
    keep = action === 'Discard draft' ? 'Keep editing' : 'Cancel',
    danger,
    confirm,
    cancel,
    busy,
    error,
    children,
}: ConfirmationProps) {
    const c = useTheme()
    const { height, fontScale } = useWindowDimensions()
    const pinned = !!children && height / fontScale >= feedback.footerRoom
    const controls = (
        <View style={s.group}>
            {!!error && <Problem text={error} />}
            {busy && <Pending focus slow="Wait for confirmation before trying again.">Waiting for the server…</Pending>}
            <View style={actions}>
                <Button title={keep} disabled={busy} press={cancel} />
                <Button title={action} primary destructive={danger} disabled={busy} press={confirm}
                    mark={danger && action.startsWith('Remove ') ? 'Trash' : undefined} />
            </View>
        </View>
    )
    return (
        <View accessibilityViewIsModal style={[s.fill, { backgroundColor: c.base }]}>
            <ScrollView contentInsetAdjustmentBehavior="automatic"
                contentContainerStyle={[s.page, !pinned && { flexGrow: 1, justifyContent: 'center' }]}>
                <T kind="title">{title}</T>
                <T>{summary}</T>
                {children}
                {!pinned && controls}
            </ScrollView>
            {pinned && <View style={[s.page, { borderTopColor: c.line, borderTopWidth: s.bar.borderBottomWidth }]}>
                {controls}
            </View>}
        </View>
    )
}

export function Field({ label, ...props }: React.ComponentProps<typeof Input>) {
    return (
        <View style={s.group}>
            <T kind="name">{label}</T>
            <Input label={label} placeholder="" {...props} />
        </View>
    )
}

export function Pick({
    title,
    items,
    value,
    choose,
}: {
    title: string
    items: Option[]
    value: string
    choose: (value: string) => void
}) {
    const c = useTheme()
    const [expanded, expand] = useState(false)
    const label = items.find((item) => item.value === value)?.label ?? value
    return (
        <View style={s.group}>
            <Button
                title={title + ', ' + label}
                style={[s.item, { backgroundColor: c.card }]}
                expanded={expanded}
                press={() => expand(!expanded)}
            >
                <View style={s.fill}>
                    <T kind="sub">{title}</T>
                    <T kind="name" lines={2}>
                        {label}
                    </T>
                </View>
                {expanded ? <T kind="sub">Close</T> : <Icon name="Next" color={c.sub} />}
            </Button>
            {expanded && (
                <Choices
                    title={'Choose ' + title.toLowerCase()}
                    items={items}
                    value={value}
                    disabled={false}
                    choose={(id) => {
                        choose(id)
                        expand(false)
                    }}
                />
            )}
        </View>
    )
}

export function options(labels: Record<string, string>): Option[] {
    return Object.entries(labels).map(([value, label]) => ({ value, label }))
}
