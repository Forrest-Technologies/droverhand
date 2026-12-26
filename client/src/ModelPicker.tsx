import React, { useState } from 'react'
import { ScrollView, View } from 'react-native'
import { modelLimit } from './botDefinition'
import type { Request } from './client'
import { Pending } from './Feedback'
import { Sheet } from './KnowledgePieces'
import ModelList, { Facts, useFavorites, useFirstFocus } from './ModelList'
import { loadingModels, noModels, typeModel, typeModelHint, withValue, type ModelChoice } from './modelChoice'
import { layout, useTheme } from './theme'
import { Button, Icon, Input, T, s } from './ui'

type Props = {
    label: string
    rows: ModelChoice[]
    /** The key of the chosen row. Nothing is chosen when it is missing. */
    value?: string
    /** What to call the chosen model until its row is here. */
    name?: string
    choose: (key: string) => void
    disabled?: boolean
    /** The provider is being asked for its models. */
    loading?: boolean
    /** Why the models could not be read, with a way to try again. */
    notice?: React.ReactNode
    /** Also takes a model the list does not have. */
    typed?: boolean
    request: Request
    /** The connection these models are of, for the person's favorites among them. */
    connection?: string
    /** Below the whole list, such as connections that offer nothing now. */
    footer?: React.ReactNode
}

/** Closed it says which model is chosen and the first of what is known about it. Pressed it opens the whole list. */
export default function ModelPicker(props: Props) {
    const { label, rows, value, disabled } = props
    const c = useTheme()
    const [open, show] = useState(false)
    const row = rows.find(item => item.key === value)
    const name = row?.name ?? props.name ?? value
    const facts = row?.facts.slice(0, 2) ?? []
    return (
        <View style={s.group} testID="ModelPickerButton">
            <T kind="name">{label}</T>
            <Button title={[label, name || 'none chosen', ...facts].join(', ')} expanded={open} disabled={disabled}
                press={() => show(true)}
                style={[s.row, { width: '100%', justifyContent: 'flex-start', backgroundColor: c.card,
                    borderWidth: layout.line, borderColor: c.edge, paddingHorizontal: layout.inset, paddingVertical: layout.gap }]}>
                <View style={s.fill}>
                    <T kind={name ? 'name' : 'body'} color={name ? undefined : c.sub}>{name || 'Choose a model'}</T>
                    {!!facts.length && <Facts facts={facts} />}
                </View>
                <View style={{ transform: [{ rotate: '90deg' }] }}>
                    <Icon name="Next" color={c.sub} size={layout.smallIcon} />
                </View>
            </Button>
            {open && <ModelChooser {...props} close={() => show(false)} />}
        </View>
    )
}

export function ModelChooser({ label, rows, value, choose, loading, notice, typed, request, connection, footer, close }: Props & {
    close: () => void
}) {
    const c = useTheme()
    const favorites = useFavorites(request, connection)
    const [query, search] = useState('')
    const [typing, type] = useState(false)
    const unlisted = !!value && !rows.some(row => row.key === value)
    const none = !rows.length && !loading && !notice
    function pick(key: string) {
        choose(key)
        close()
    }
    if (typed && (typing || none)) return (
        <Sheet title={label} close={close}>
            <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={s.page}>
                {none ? <T>{noModels}</T>
                    : <Button title="Back to the list" icon="‹" press={() => type(false)} style={s.listAction} />}
                <TypedModel start={unlisted ? value : ''} use={pick} />
            </ScrollView>
        </Sheet>
    )
    return (
        <Sheet title={label} close={close}>
            <ModelList
                picking
                // A model that nobody listed is said to be that only once the list is known.
                rows={typed && rows.length && value ? withValue(rows, value) : rows}
                value={value}
                query={query}
                search={search}
                favorites={connection ? favorites : undefined}
                choose={row => pick(row.key)}
                footer={footer}
                empty={loading ? <Pending>{loadingModels}</Pending> : <>{notice}</>}
            />
            {typed && (
                <View style={{ borderTopWidth: layout.line, borderColor: c.line, padding: layout.gap }}>
                    <Button title={typeModel} mark="Pencil" press={() => type(true)} style={{ alignSelf: 'flex-start' }} />
                </View>
            )}
        </Sheet>
    )
}

function TypedModel({ start, use }: { start: string; use: (model: string) => void }) {
    const field = useFirstFocus(true)
    const [text, write] = useState(start)
    const model = text.trim()
    return (
        <View style={s.group}>
            <T kind="name">Model ID</T>
            <Input
                ref={field}
                label="Model ID"
                placeholder=""
                autoCapitalize="none"
                autoCorrect={false}
                maxLength={modelLimit}
                value={text}
                onChangeText={write}
                returnKeyType="done"
                onSubmitEditing={() => { if (model) use(model) }}
            />
            <T kind="sub">{typeModelHint}</T>
            <Button title="Use this model" primary disabled={!model} press={() => use(model)} style={s.listAction} />
        </View>
    )
}
