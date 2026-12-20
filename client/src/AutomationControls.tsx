import React, { useState } from 'react'
import { Modal, ScrollView, View } from 'react-native'
import { Button, Icon, Input, Problem, T, s } from './ui'
import { useTheme } from './theme'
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

export function useDraftExit({ guard, busy, cancel }: EditorProps, dirty: boolean) {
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
    confirm: () => void
    cancel: () => void
    busy: boolean
    error?: string
}

export function Confirmation(props: ConfirmationProps) {
    return (
        <Modal
            accessibilityLabel={props.title}
            visible
            onRequestClose={() => {
                if (!props.busy) props.cancel()
            }}
        >
            <ConfirmationBody {...props} />
        </Modal>
    )
}

export function ConfirmationBody({
    title,
    summary,
    action,
    danger,
    confirm,
    cancel,
    busy,
    error,
}: ConfirmationProps) {
    const c = useTheme()
    return (
        <ScrollView
            contentInsetAdjustmentBehavior="automatic"
            style={{ backgroundColor: c.base }}
            contentContainerStyle={[s.page, { flexGrow: 1, justifyContent: 'center' }]}
        >
            <View accessibilityViewIsModal style={s.group}>
                <T kind="title">{title}</T>
                <T>{summary}</T>
                {!!error && <Problem text={error} />}
                <View style={actions}>
                    <Button
                        title={action === 'Discard draft' ? 'Keep editing' : 'Cancel'}
                        disabled={busy}
                        press={cancel}
                    />
                    <Button title={action} primary={!danger} disabled={busy} press={confirm}>
                        {danger ? (
                            <T color={c.error} kind="name">
                                {action}
                            </T>
                        ) : undefined}
                    </Button>
                </View>
                {busy && <T kind="sub">Waiting for the server…</T>}
            </View>
        </ScrollView>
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
