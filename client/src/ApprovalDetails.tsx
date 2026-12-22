import React, { useState } from 'react'
import { View } from 'react-native'
import { approvalFields } from './approvalFields'
import { Button, T } from './ui'

export function ApprovalDetails({ tool, raw }: { tool?: string; raw?: string | null }) {
    const [expanded, setExpanded] = useState(false)
    const rows = raw ? approvalFields(raw, tool) : []
    return (
        <>
            {rows === null ? <T select>{raw}</T> : rows.map(({ label, value }, index) => (
                <View key={index}>
                    {!!label && <T kind="sub">{label}</T>}
                    <T select>{value}</T>
                </View>
            ))}
            {(!!tool || (!!raw && rows !== null)) && (
                <Button
                    title={expanded ? 'Hide technical details' : 'Show technical details'}
                    expanded={expanded}
                    style={{ alignSelf: 'flex-start' }}
                    press={() => setExpanded(!expanded)}
                />
            )}
            {expanded && !!tool && <T kind="mono" select>{tool}</T>}
            {expanded && !!raw && rows !== null && <T kind="mono" select>{raw}</T>}
        </>
    )
}
