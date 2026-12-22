import { Confirmation } from './AutomationControls'
import React from 'react'
import { View } from 'react-native'
import { Disclosure } from './Feedback'
import { T, s } from './ui'
import { useTheme } from './theme'
import type { Definition } from './toolConnections'

function hint(value: Definition['serverHint']) {
    switch (value) {
        case 'read_only': return 'Read-only'
        case 'destructive': return 'Potentially destructive'
        case 'unspecified': return 'No safety hint'
        default: return 'Not recorded'
    }
}

export function changeSummary(previous: Definition | null, current: Definition) {
    if (!previous) return 'No previous definition recorded'
    const fields = [
        (previous.title ?? '').trim() !== (current.title ?? '').trim() && 'Title',
        previous.description !== current.description && 'Description',
        previous.inputSchema !== current.inputSchema && 'Input schema',
        previous.serverHint !== current.serverHint && (previous.serverHint
            ? hint(previous.serverHint) + ' → ' + hint(current.serverHint)
            : 'Previous hint unknown → ' + hint(current.serverHint)),
    ].filter(Boolean)
    return fields.join(', ') || 'Earlier metadata unavailable'
}

export default function DefinitionComparison({ current, previous, compact }: {
    current: Definition
    previous: Definition | null
    compact?: boolean
}) {
    const c = useTheme()
    const title = (previous?.title ?? '').trim() !== (current.title ?? '').trim()
    const description = previous?.description !== current.description
    const schema = previous?.inputSchema !== current.inputSchema
    const showHint = !previous?.serverHint || previous.serverHint !== current.serverHint
    return (
        <View style={s.group}>
            {!compact && <>
                <T kind="chatName">Review for all bots</T>
                <T>Accepting restores this tool for every bot in this space that already has access.</T>
                <T kind="name">{changeSummary(previous, current)}</T>
            </>}
            {(!previous?.serverHint || !current.serverHint) && (
                <T kind="sub">The server didn’t save both safety hints. Check the current definition before accepting.</T>
            )}
            {(title || description || showHint) && [previous, current].map((snapshot, index) => snapshot && (
                <View key={index} style={[s.panel, { backgroundColor: c.panel }]}>
                    <T kind="sub">{index ? 'Current definition' : 'Last accepted'}</T>
                    {title && <T kind="name" select>{snapshot.title || 'No title'}</T>}
                    {description && <T select>{snapshot.description || 'No description provided.'}</T>}
                    {showHint && <T>Server safety hint — {hint(snapshot.serverHint)}</T>}
                </View>
            ))}
            {!description && <T select>{current.description || 'No description provided.'}</T>}
            <Disclosure title={schema ? 'Compare input schemas' : 'Input schema'}>
                {schema && previous && <>
                    <T kind="sub">Last accepted</T>
                    <T kind="mono" select>{previous.inputSchema || 'No saved schema'}</T>
                    <T kind="sub">Current definition</T>
                </>}
                <T kind="mono" select>{current.inputSchema || 'No current schema'}</T>
            </Disclosure>
        </View>
    )
}

export function ConfirmDefinition({ name, confirm, cancel, busy }: {
    name: string
    confirm: () => void
    cancel: () => void
    busy: boolean
}) {
    return <Confirmation title="Accept for every bot in this space?"
        summary="Existing grants will apply to the changed tool. No new grants will be added."
        action="Confirm for all bots" {...{ confirm, cancel, busy }}>
        <T kind="mono" select>{name}</T>
    </Confirmation>
}
