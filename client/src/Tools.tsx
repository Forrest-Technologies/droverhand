import { useBackAction } from './bridge'
import React, { useEffect, useState } from 'react'
import { ActivityIndicator, FlatList, ScrollView, View } from 'react-native'
import { Button, T, Input, Problem, Row, s } from './ui'
import { type Bot, type Request, failure } from './client'
import { useTheme } from './theme'

import { grantProblem, toolSearchRows, type CrewTool as Tool } from './botToolGrants'
import Review from './ToolReview'
import GroupAccess from './GroupAccess'
import { toolGroups, type ToolGroup } from './toolGroups'

function limit(tool: Tool) {
    if (tool.ceiling !== 'allow')
        return 'Limit' + (tool.ceilingBotName ? ' from ' + tool.ceilingBotName : '') + ' — ' + tool.ceiling
    if (tool.alwaysAsks) return 'Always asks for approval'
    return tool.name
}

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
    const [groupId, openGroup] = useState('')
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
        setItems([])
        setFilter('')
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
    const groups = toolGroups(items)
    const group = groups.find((entry) => entry.id === groupId)
    function goBack() {
        if (busy && (selected || group)) return
        setError('')
        if (review) showReview(false)
        else if (selected) select(undefined)
        else if (group) openGroup('')
        else back()
    }
    function clearSearch() {
        setFilter('')
    }
    useBackAction(!!selected || !!group, goBack)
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
    const query = filter.trim()
    const searching = !!query
    const rows: (Tool | ToolGroup)[] = group ? group.tools : toolSearchRows(groups, filter)
    function apply(saved: Tool[]) {
        const changed = new Map(saved.map((row) => [row.toolId, row]))
        setItems((rows) => rows.map((row) => changed.get(row.toolId) ?? row))
    }
    return (
        <View style={[s.page, s.fill]}>
            <View style={s.row}>
                <Button
                    title={
                        review
                            ? 'Back to tool'
                            : selected && group
                              ? 'Back to group'
                              : selected || group
                                ? 'Back to tools'
                                : backTitle
                    }
                    icon="‹"
                    disabled={busy && !!(selected || group)}
                    press={goBack}
                />
                <View style={s.fill}>
                    <T kind="name" one>
                        {selected?.title || group?.name || 'Tool grants'}
                    </T>
                    <T kind="sub" one>
                        {bot.name}
                    </T>
                </View>
            </View>
            {!!error && <Problem text={error} retry={selected ? undefined : () => refresh((n) => n + 1)} />}
            {busy && !selected && !group && <T kind="sub">Loading tools…</T>}
            {busy && !!selected && <ActivityIndicator color={c.intent} />}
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
                                Changes take effect immediately for {bot.name}. Access for reporting bots can
                                also change.
                            </T>
                            <Button title="Save tool access" primary press={save} disabled={busy} />
                        </>
                    )}
                </ScrollView>
            ) : (
                <>
                    {!group && (
                        <View style={[s.row, { alignItems: 'stretch' }]}>
                            <View style={s.fill}>
                                <Input
                                    label="Find a tool"
                                    value={filter}
                                    onChangeText={setFilter}
                                    autoCapitalize="none"
                                    autoCorrect={false}
                                />
                            </View>
                            {!!filter && (
                                <Button title="Clear search" press={clearSearch}>
                                    <T>Clear</T>
                                </Button>
                            )}
                        </View>
                    )}
                    {searching && groups.some((entry) => entry.tools.length > 1) && (
                        <T kind="sub">Clear the search to change a whole group.</T>
                    )}
                    <FlatList
                        key={groupId + '/' + retry}
                        data={rows}
                        keyExtractor={(t) => ('tools' in t ? t.id : t.toolId)}
                        keyboardShouldPersistTaps="handled"
                        ListHeaderComponent={
                            group && (
                                <GroupAccess
                                    {...{ bot, group, request, busy, apply }}
                                    lock={setBusy}
                                    reload={() => refresh((n) => n + 1)}
                                />
                            )
                        }
                        renderItem={({ item: t }) =>
                            'tools' in t ? (
                                <Row
                                    title={t.name}
                                    detail={t.tools.length + ' tools'}
                                    tag={t.tools.filter((tool) => tool.grant !== 'off').length + ' on'}
                                    press={() => openGroup(t.id)}
                                />
                            ) : (
                                <Row
                                    title={t.title || t.name}
                                    detail={
                                        t.state === 'missing'
                                            ? 'Unavailable'
                                            : t.needsReview
                                              ? 'Needs review'
                                              : group
                                                ? limit(t)
                                                : t.connectionName || t.description
                                    }
                                    tag={t.grant}
                                    press={() => {
                                        select(t)
                                        setGrant(t.grant)
                                    }}
                                />
                            )
                        }
                        ListEmptyComponent={
                            !error && !busy ? (
                                <View accessibilityLiveRegion="polite" style={s.group}>
                                    <T kind="sub">{searching ? 'No matching tools.' : 'No tools available.'}</T>
                                    {searching ? (
                                        <T kind="sub">Try another word or clear the search.</T>
                                    ) : (
                                        <T kind="sub">Connect a tool server to add tools.</T>
                                    )}
                                </View>
                            ) : undefined
                        }
                    />
                </>
            )}
        </View>
    )
}
