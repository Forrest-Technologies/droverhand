import { Inspector } from './ScreenNavigation'
import React, { useRef, useState } from 'react'
import { SafeAreaView, ScrollView, View } from 'react-native'
import { type Request, failure } from './client'
import DefinitionComparison, { changeSummary } from './DefinitionComparison'
import { useOptions } from './EditorChoices'
import { Pending } from './Feedback'
import { useTheme } from './theme'
import type { CatalogTool } from './toolConnections'
import { Button, Problem, T, s } from './ui'

type Props = {
    connection: string
    name: string
    request: Request
    disabled: boolean
    primary?: boolean
    reload: () => void
}

export default function ConnectionReview(props: Props) {
    const [open, show] = useState(false)
    return <>
        <Button title="Review tool changes" primary={props.primary} disabled={props.disabled} press={() => show(true)} />
        {open && <ReviewDialog {...props} close={() => show(false)} />}
    </>
}

function ReviewDialog({ connection, name, request, reload, close }: Props & { close: () => void }) {
    const c = useTheme()
    const { data, notice, loading, refresh } = useOptions<CatalogTool[]>(request, 'connectionTools',
        { connection, view: 'editor' })
    const [error, fail] = useState('')
    const [saving, save] = useState(false)
    const sending = useRef(false)
    const pending = data?.filter(tool => tool.needsReview && tool.state === 'available') ?? []
    const count = pending.length
    const incomplete = pending.some(tool => !tool.change)
    function cancel() {
        if (sending.current) return
        close()
        if (data && !count) reload()
    }
    async function accept() {
        if (sending.current || !count || incomplete || error) return
        sending.current = true
        save(true)
        try {
            const tools = pending.map(tool => ({ toolId: tool.id, definitionHash: tool.change?.definitionHash }))
            await request('reviewConnectionTools', { connection, tools })
            close()
            reload()
        } catch (e) {
            fail(failure(e))
            sending.current = false
            save(false)
        }
    }
    return (
        <Inspector visible accessibilityLabel="Review tool changes" onRequestClose={cancel}>
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                <ScrollView style={s.fill} contentContainerStyle={s.page}>
                    <View style={s.group}>
                        <T kind="title">Review tool changes</T>
                        <T kind="name">{name}</T>
                        {loading ? <Pending>Checking tool definitions…</Pending> : notice}
                        {data && (count ? <>
                            <T>{count === 1 ? 'One tool is paused.' : count + ' tools are paused.'} Accepting restores the listed tools for every bot in this space that already has access.</T>
                            <T kind="sub">New tools stay off. Expand a tool to compare definitions.</T>
                        </> : <T>No available tools need review.</T>)}
                    </View>
                    {pending.map(tool => <ChangeRow key={tool.id} tool={tool} />)}
                </ScrollView>
                <View style={[s.page, { borderTopWidth: s.bar.borderBottomWidth, borderColor: c.line }]}>
                    {saving ? <Pending focus>Accepting changes…</Pending> : <>
                        {(error || incomplete) ? <Problem text={error || 'Some definitions are missing. Reload the tools.'}
                            retry={() => { fail(''); refresh() }} /> : count > 0 && (
                            <Button primary title={count === 1 ? 'Accept change' : 'Accept all changes'} press={accept} />
                        )}
                        <Button title={count ? 'Cancel' : 'Close'} press={cancel} />
                    </>}
                </View>
            </SafeAreaView>
        </Inspector>
    )
}

function ChangeRow({ tool }: { tool: CatalogTool }) {
    const c = useTheme()
    const [open, expand] = useState(false)
    const { change, name, title } = tool
    if (!change) return <T>{title || name} — Definition unavailable</T>
    const current = { ...tool, ...change }
    const summary = changeSummary(change.reviewed, current)
    return (
        <View style={s.group}>
            <Button title={[title || name, summary].join(', ')} expanded={open} press={() => expand(!open)}
                style={[s.row, { backgroundColor: c.panel }]}>
                <View style={s.fill}>
                    <T kind="name" lines={2}>{title || name}</T>
                    <T kind="sub">{summary}</T>
                </View>
                <T color={c.intent}>{open ? 'Hide' : 'Compare'}</T>
            </Button>
            {open && <>
                <T kind="mono" select>{name}</T>
                <DefinitionComparison compact previous={change.reviewed} current={current} />
            </>}
        </View>
    )
}
