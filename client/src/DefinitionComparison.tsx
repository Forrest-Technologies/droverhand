import { Confirmation } from './AutomationControls'
import React from 'react'
import { View } from 'react-native'
import { Disclosure } from './Feedback'
import { T, s } from './ui'
import { useTheme } from './theme'

type Snapshot = { title?: string | null; description?: string; inputSchema: string | null }

export default function DefinitionComparison({ current, previous }: {
    current: Snapshot
    previous: Snapshot | null
}) {
    const c = useTheme()
    const changed = previous && [
        (previous.title ?? '') !== (current.title ?? '') && 'title',
        previous.description !== current.description && 'description',
        previous.inputSchema !== current.inputSchema && 'input schema',
    ].filter(Boolean)
    return (
        <View style={s.group}>
            <T kind="chatName">Review for all bots</T>
            <T>New runs can’t use this tool until it’s reviewed. Accepting applies existing grants to the new definition for every bot in this space.</T>
            <T kind="name">{!changed ? 'No previously accepted definition.' : changed.length
                ? 'Changed fields — ' + changed.join(', ') : 'No visible field changes'}</T>
            {[previous, current].map((snapshot, index) => snapshot && (
                <View key={index} style={[s.panel, { backgroundColor: c.panel }]}>
                    <T kind="sub">{index ? 'Current definition' : 'Last accepted'}</T>
                    {!!snapshot.title && <T kind="name" select>{snapshot.title}</T>}
                    <T select>{snapshot.description || 'No description provided.'}</T>
                </View>
            ))}
            <Disclosure title="Compare input schemas">
                {previous && <>
                    <T kind="sub">Last accepted</T>
                    <T kind="mono" select>{previous.inputSchema || 'No saved schema'}</T>
                </>}
                <T kind="sub">Current definition</T>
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
