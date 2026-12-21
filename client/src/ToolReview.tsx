import React, { useState } from 'react'
import type { ToolReview, CrewTool } from './botToolGrants'
import { type Request } from './client'
import { Button, Problem, T } from './ui'
import DefinitionComparison, { ConfirmDefinition } from './DefinitionComparison'
import { FocusTarget, Pending } from './Feedback'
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
    const { data, notice, refresh, loading } = useOptions<ToolReview>(request, 'toolChange', { bot, tool })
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
        } catch {
            fail('Couldn’t confirm the change. Reload the definition before accepting again.')
            ask(false)
        } finally {
            lock(false)
        }
    }
    return (
        <>
            {loading ? <Pending focus>Checking the definition…</Pending> : notice}
            {!!error && (
                <FocusTarget label={error}><Problem
                    text={error}
                    retry={() => {
                        fail('')
                        refresh()
                    }}
                /></FocusTarget>
            )}
            {data && !error && (
                <>
                    <FocusTarget label={data.name}><T kind="mono" select>{data.name}</T></FocusTarget>
                    {data.needsReview && data.inputSchema ? (
                        <>
                            <DefinitionComparison previous={data.reviewed} current={data} />
                            <Button title="Accept change" primary press={() => ask(true)} />
                            {confirm && <ConfirmDefinition name={data.name} confirm={accept} cancel={() => ask(false)} busy={busy} />}
                        </>
                    ) : (
                        <T>There’s no pending definition to accept.</T>
                    )}
                </>
            )}
        </>
    )
}
