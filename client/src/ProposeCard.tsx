import React, { useEffect, useState } from 'react'
import { View } from 'react-native'
import { failure, type Request } from './client'
import { Pending } from './Feedback'
import { useTheme } from './theme'
import { Button, Problem, T, s } from './ui'
import type { CatalogTool } from './toolConnections'
import type { Proposal } from './proposal'

export default function ProposeCard({
    proposal, bot, request, manage, waiting, connection, answer,
}: {
    proposal: Proposal
    bot: string
    request: Request
    manage: boolean
    waiting: boolean
    connection?: string
    answer: (approve: boolean) => void
}) {
    const c = useTheme()
    const [tools, setTools] = useState<CatalogTool[]>()
    const [problem, setProblem] = useState('')
    const [busy, setBusy] = useState('')
    async function load() {
        if (!connection) return
        setBusy('Loading tools…')
        try {
            setTools(await request<CatalogTool[]>('connectionTools', { connection, view: 'editor' }))
        } catch (error) {
            setProblem(failure(error))
        } finally {
            setBusy('')
        }
    }
    useEffect(() => {
        if (connection) void load()
    }, [connection])
    return (
        <View style={[s.panel, { backgroundColor: c.card }]} accessibilityLabel={`Add tool server ${proposal.name}`}>
            <T kind="name">Add tool server?</T>
            <T kind="title">{proposal.host}</T>
            <T kind="mono">{proposal.url}</T>
            <T kind="sub">Proposed by {bot}</T>
            <T>“{proposal.name}”</T>
            {!!proposal.purpose && <T kind="sub">“{proposal.purpose}”</T>}
            {proposal.local && <T>This address is on your own network.</T>}
            {!!connection && !tools && !busy && (
                <Button title="Show listed tools" press={() => void load()} />
            )}
            {!!busy && <Pending>{busy}</Pending>}
            {tools?.slice(0, 10).map((tool) => (
                <View key={tool.id} style={s.group}>
                    <T kind="mono">{tool.name}</T>
                    <T kind="sub">Written by the server</T>
                </View>
            ))}
            {!!problem && <Problem text={problem} />}
            {waiting && (
                manage ? (
                    <View style={[s.row, { flexWrap: 'wrap' }]}>
                        <Button title="Connect" primary press={() => answer(true)} />
                        <Button title="Decline" press={() => answer(false)} />
                    </View>
                ) : (
                    <T>An owner or admin of this space can connect this tool server.</T>
                )
            )}
        </View>
    )
}
