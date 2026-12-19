import React, { useState } from 'react'
import { View } from 'react-native'
import type { ToolReview, CrewTool } from './botToolGrants'
import { failure, type Request } from './client'
import { Button, Problem, T, s } from './ui'
import { useOptions } from './EditorChoices'

export default function Review({
    bot,
    tool,
    request,
    accepted,
    busy,
    lock,
}: {
    bot: string
    tool: string
    request: Request
    accepted: (item: CrewTool) => void
    busy: boolean
    lock: (value: boolean) => void
}) {
    const { data, notice, refresh } = useOptions<ToolReview>(request, 'toolChange', { bot, tool })
    const [confirm, ask] = useState(false)
    const [error, fail] = useState('')
    async function accept() {
        if (!data?.needsReview || !data.inputSchema || busy || !confirm || error) return
        lock(true)
        try {
            accepted(
                await request<CrewTool>('acceptToolChange', {
                    bot,
                    tool,
                    connection: data.connectionId,
                    definitionHash: data.definitionHash,
                }),
            )
        } catch (e) {
            fail(failure(e) + ' Reload the definition before accepting.')
            ask(false)
        } finally {
            lock(false)
        }
    }
    return (
        <>
            {notice}
            {!!error && (
                <Problem
                    text={error}
                    retry={() => {
                        fail('')
                        refresh()
                    }}
                />
            )}
            {data && !error && (
                <>
                    <T kind="mono" one>
                        {data.name}
                    </T>
                    {[data.reviewed, data].map((snapshot, index) => (
                        <View key={index} style={s.group}>
                            <T kind="name">{index ? 'Current definition' : 'Last accepted'}</T>
                            {snapshot ? (
                                <>
                                    {!!snapshot.title && data.reviewed?.title !== data.title && (
                                        <T>{snapshot.title}</T>
                                    )}
                                    {!!snapshot.description && <T select>{snapshot.description}</T>}
                                    <T kind="mono" select>
                                        {snapshot.inputSchema || 'No saved schema'}
                                    </T>
                                </>
                            ) : (
                                <T kind="sub">No previously accepted definition.</T>
                            )}
                        </View>
                    ))}
                    {data.needsReview && data.inputSchema ? (
                        <>
                            <T>
                                Accepting ends the extra approval check for every bot in this space.
                                Existing grants stay the same.
                            </T>
                            {confirm ? (
                                <Button
                                    title="Confirm for all bots"
                                    primary
                                    disabled={busy}
                                    press={accept}
                                />
                            ) : (
                                <Button title="Accept change" disabled={busy} press={() => ask(true)} />
                            )}
                        </>
                    ) : (
                        <T>There’s no pending definition to accept.</T>
                    )}
                </>
            )}
        </>
    )
}
