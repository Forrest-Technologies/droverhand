import { useBackAction } from './bridge'
import React, { useEffect, useState } from 'react'
import { ActivityIndicator, FlatList, ScrollView, View } from 'react-native'
import { Button, T, Input, Problem, Row, s } from './ui'
import { type Bot, type Request, failure } from './client'
import { useTheme } from './theme'

import { grantProblem, type CrewTool as Tool } from './botToolGrants'
import Review from './ToolReview'

export default function Tools({
    bot,
    request,
    back,
    backTitle = 'Back to crew',
}: {
    bot: Bot
    request: Request
    back: () => void
    backTitle?: string
}) {
    const c = useTheme()
    const [review, showReview] = useState(false)
    const [items, setItems] = useState<Tool[]>([]),
        [selected, select] = useState<Tool>(),
        [grant, setGrant] = useState('')
    const [busy, setBusy] = useState(true),
        [error, setError] = useState(''),
        [filter, setFilter] = useState(''),
        [retry, refresh] = useState(0)
    useEffect(() => {
        let active = true
        setError('')
        setBusy(true)
        request<Tool[]>('tools', { bot: bot.id })
            .then((rows) => {
                if (active) setItems(rows)
            })
            .catch((e) => {
                if (active) setError(failure(e))
            })
            .finally(() => {
                if (active) setBusy(false)
            })
        return () => {
            active = false
        }
    }, [bot.id, retry])
    function goBack() {
        if (busy && selected) return
        setError('')
        if (review) showReview(false)
        else if (selected) select(undefined)
        else back()
    }
    useBackAction(!!selected, goBack)
    async function save() {
        if (!selected || busy || grant === selected.grant) return
        setBusy(true)
        setError('')
        try {
            const saved = await request<Tool>('grant', { bot: bot.id, tool: selected.toolId, grant })
            setItems((rows) => rows.map((t) => (t.toolId === saved.toolId ? saved : t)))
            select(undefined)
        } catch (e) {
            setError(failure(e))
        } finally {
            setBusy(false)
        }
    }
    const filtered = items.filter((t) =>
        [t.name, t.title, t.connectionName].join(' ').toLowerCase().includes(filter.trim().toLowerCase()),
    )
    return (
        <View style={[s.page, s.fill]}>
            <View style={s.row}>
                <Button
                    title={review ? 'Back to tool' : selected ? 'Back to tools' : backTitle}
                    icon="‹"
                    disabled={busy && !!selected}
                    press={goBack}
                />
                <View style={s.fill}>
                    <T kind="name" one>
                        {selected?.title || 'Tool grants'}
                    </T>
                    <T kind="sub" one>
                        {bot.name}
                    </T>
                </View>
            </View>
            {!!error && <Problem text={error} retry={selected ? undefined : () => refresh((n) => n + 1)} />}
            {busy && <ActivityIndicator color={c.intent} />}
            {selected && review ? (
                <ScrollView contentContainerStyle={s.group}>
                    <Review
                        bot={bot.id}
                        tool={selected.toolId}
                        request={request}
                        busy={busy}
                        lock={setBusy}
                        accepted={(item) => {
                            setItems((rows) => rows.map((row) => (row.toolId === item.toolId ? item : row)))
                            select(item)
                            setGrant(item.grant)
                            showReview(false)
                        }}
                    />
                </ScrollView>
            ) : selected ? (
                <ScrollView contentContainerStyle={s.group}>
                    <T kind="mono" one>
                        {selected.name}
                    </T>
                    <T>{selected.description}</T>
                    <T kind="sub">{selected.connectionName || 'Built in'}</T>
                    <T kind="name">Access</T>
                    <View style={[s.row, { flexWrap: 'wrap' }]}>
                        {(['off', 'ask', 'allow'] as const).map((v) => (
                            <Button
                                key={v}
                                title={v[0].toUpperCase() + v.slice(1)}
                                active={grant === v}
                                disabled={busy || !!grantProblem(selected, v)}
                                press={() => setGrant(v)}
                            />
                        ))}
                    </View>
                    {selected.ceilingBotName && (
                        <T>
                            Limit from {selected.ceilingBotName} is {selected.ceiling}.
                        </T>
                    )}
                    {selected.alwaysAsks && <T>This tool always needs approval.</T>}
                    {selected.needsReview && (
                        <>
                            <T>Tool changed. Each use needs approval until reviewed.</T>
                            {selected.canReview && (
                                <Button
                                    title="Review definition"
                                    disabled={busy || grant !== selected.grant}
                                    press={() => {
                                        setError('')
                                        showReview(true)
                                    }}
                                />
                            )}
                        </>
                    )}
                    {!!selected.setup && <T kind="sub">{selected.setup}</T>}
                    {selected.state === 'missing' && <T>This tool is unavailable.</T>}
                    {grant !== selected.grant && (
                        <>
                            <T>
                                Changes take effect immediately for {bot.name}. Access for reporting bots
                                can also change.
                            </T>
                            <Button title="Save tool access" primary press={save} disabled={busy} />
                        </>
                    )}
                </ScrollView>
            ) : (
                <>
                    <Input
                        label="Find a tool"
                        value={filter}
                        onChangeText={setFilter}
                        clearButtonMode="while-editing"
                    />
                    <FlatList
                        data={filtered}
                        keyExtractor={(t) => t.toolId}
                        keyboardShouldPersistTaps="handled"
                        renderItem={({ item: t }) => (
                            <Row
                                title={t.title || t.name}
                                detail={t.needsReview ? 'Needs review' : t.connectionName || t.description}
                                tag={t.grant}
                                press={() => {
                                    select(t)
                                    setGrant(t.grant)
                                }}
                            />
                        )}
                        ListEmptyComponent={
                            !error && !busy ? (
                                <T kind="sub">{filter ? 'No matching tools.' : 'No tools available.'}</T>
                            ) : undefined
                        }
                    />
                </>
            )}
        </View>
    )
}
