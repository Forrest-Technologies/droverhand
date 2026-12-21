import { useBackAction } from './bridge'
import React, { useEffect, useRef, useState } from 'react'
import { FlatList, Platform, ScrollView, View } from 'react-native'
import { Button, T, Input, Problem, Row, s } from './ui'
import { type Bot, type Request, failure } from './client'
import { useTheme } from './theme'
import { Disclosure, FocusTarget, Pending, Recovery } from './Feedback'
import { Confirmation } from './AutomationControls'
import { useEditorExit, type Guard } from './useEditorExit'

import { grantOf, grantProblem, toolSearchRows, type CrewTool as Tool } from './botToolGrants'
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
    guard,
    target,
    backTitle = 'Back to crew',
}: {
    bot: Bot
    request: Request
    back: () => void
    guard: Guard
    target?: { toolId: string; connection: string }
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
    const [message, notify] = useState('')
    const [discarding, ask] = useState(false)
    const [checking, check] = useState(false)
    const origin = useRef<React.ComponentRef<typeof View>>(null)
    const [returning, remember] = useState('')
    const dirty = !!selected && grant !== selected.grant
    const { leave, discard } = useEditorExit(guard, dirty, busy && !!(selected || groupId),
        () => ask(false), () => ask(true))
    useEffect(() => {
        if (!selected && returning && Platform.OS === 'web') {
            const frame = requestAnimationFrame(() => origin.current?.focus())
            return () => cancelAnimationFrame(frame)
        }
    }, [selected, returning])
    useEffect(() => {
        let active = true
        setError('')
        setBusy(true)
        setItems([])
        request<Tool[]>('tools', { bot: bot.id })
            .then((rows) => {
                if (!active) return
                if (target) {
                    const match = rows.find(t => t.toolId === target.toolId && t.groupId === target.connection)
                    if (!match) return setError('This tool is unavailable for this bot. Go back and choose another bot.')
                    select(match)
                    setGrant(match.grant)
                }
                setItems(rows)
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
    }, [bot.id, request, retry, target?.toolId, target?.connection])
    const groups = toolGroups(items)
    const group = groups.find((entry) => entry.id === groupId)
    function reload() {
        // Clear the old decisions before mounting a fresh group, even for one render.
        setItems([])
        setBusy(true)
        setError('')
        refresh(n => n + 1)
    }
    function goBack() {
        if (busy && (selected || group)) return
        setError('')
        notify('')
        if (review) showReview(false)
        else if (target) back()
        else if (selected) select(undefined)
        else if (group) openGroup('')
        else back()
    }
    function clearSearch() {
        setFilter('')
    }
    function close() {
        if (dirty) leave(goBack)
        else goBack()
    }
    useBackAction(!!target || !!selected || !!group, close)
    async function verify() {
        if (!selected || busy) return
        setBusy(true)
        check(true)
        try {
            const listed = await request<Tool[]>('tools', { bot: bot.id })
            const current = listed.find(t => t.toolId === selected.toolId && (!target || t.groupId === target.connection))
            setItems(listed)
            setError('')
            select(current)
            if (!current) notify('This tool is no longer listed.')
            else if (current.grant === grant) notify('The saved access matches your choice.')
            else {
                if ((current.state === 'missing' && grant !== 'off') || grantProblem(current, grantOf({ grant }))) setGrant(current.grant)
                notify('Access reloaded. Check the saved setting before making changes.')
            }
        } catch {
            setError('Couldn’t check saved access. Reload tools before trying again.')
        } finally {
            check(false)
            setBusy(false)
        }
    }
    async function save() {
        if (!selected || busy || error || grant === selected.grant) return
        notify('')
        setBusy(true)
        setError('')
        try {
            const saved = await request<Tool>('grant', { bot: bot.id, tool: selected.toolId, grant, reviewed: selected })
            apply([saved])
            notify('Access saved as ' + saved.grant + ' for ' + bot.name + '.')
            if (target) { select(saved); setGrant(saved.grant) }
            else select(undefined)
        } catch {
            setError('Couldn’t confirm this change. Reload tools to check saved access before trying again.')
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
                            : target ? backTitle
                            : selected && group
                              ? 'Back to group'
                              : selected || group
                                ? 'Back to tools'
                                : backTitle
                    }
                    icon="‹"
                    disabled={busy && !!(selected || group)}
                    press={close}
                />
                <View style={s.fill}>
                    {selected || group ? (
                        <T kind="name" one>{review ? 'Review definition' : selected ? 'Tool access' : group?.name}</T>
                    ) : (
                        <FocusTarget key={retry} label={'Tool grants for ' + bot.name}><T kind="name">Tool grants</T></FocusTarget>
                    )}
                    <T kind="sub" one>
                        {bot.name}
                    </T>
                </View>
            </View>
            {discarding && <Confirmation title="Discard this draft?" summary="Your tool access choice hasn’t been saved."
                action="Discard draft" danger busy={false} cancel={() => ask(false)} confirm={discard} />}
            {!!error && !selected && <FocusTarget label="Couldn’t load tools">
                <Problem text={'Couldn’t load tools. ' + error} retry={reload} />
            </FocusTarget>}
            {!!message && <FocusTarget label={message}>
                <View accessibilityLiveRegion="polite"><T lines={3}>{message}</T></View>
            </FocusTarget>}
            {busy && !selected && !group && <Pending>Loading tools…</Pending>}
            {selected && review ? (
                <ScrollView contentContainerStyle={s.group}>
                    <Review
                        bot={bot.id}
                        tool={selected.toolId}
                        request={request}
                        busy={busy}
                        lock={setBusy}
                        accepted={(item) => {
                            apply([item])
                            notify('Definition accepted for all bots. Existing grants are unchanged.')
                            select(item)
                            setGrant(item.grant)
                            showReview(false)
                        }}
                    />
                </ScrollView>
            ) : selected ? (
                <ScrollView contentContainerStyle={s.group}>
                    <FocusTarget label={selected.title}>
                        <T kind="chatName">{selected.title}</T>
                        <T kind="sub" lines={2}>{selected.connectionName || (selected.groupId === 'local' ? 'Your computers' : selected.source === 'connection' ? 'Connected tool' : 'Built in')}</T>
                    </FocusTarget>
                    {selected.name !== selected.title && <T kind="mono" select>{selected.name}</T>}
                    <T kind="name">Access</T>
                    <T color={c.sub}>{dirty ? 'Saved as ' + selected.grant + ' → ' + grant : 'Saved as ' + selected.grant}</T>
                    <View style={[s.row, { flexWrap: 'wrap' }]}>
                        {(['off', 'ask', 'allow'] as const).map((v) => (
                            <Button
                                key={v}
                                title={v[0].toUpperCase() + v.slice(1)}
                                active={grant === v}
                                disabled={busy || !!error || (selected.state === 'missing' && v !== 'off') || !!grantProblem(selected, v)}
                                press={() => { notify(''); setGrant(v) }}
                            />
                        ))}
                    </View>
                    {grant === 'ask' && !selected.alwaysAsks && <T kind="sub">Ask follows the bot’s approval settings. Some actions may run without asking.</T>}
                    {grant === 'allow' && !selected.needsReview && selected.state !== 'missing' && <T kind="sub">The bot may use this tool without asking. Rules still apply.</T>}
                    {selected.ceilingBotName && (
                        <T>
                            Limit from {selected.ceilingBotName} is {selected.ceiling}.
                        </T>
                    )}
                    {selected.alwaysAsks && <T>This tool always needs approval.</T>}
                    {selected.needsReview && (
                        <>
                            <T>New runs can’t use this changed tool until it’s reviewed for all bots.</T>
                            {selected.canReview && (
                                <Button
                                    title="Review definition"
                                    disabled={busy || !!error || dirty}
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
                    {dirty && (
                        <T>{selected.source === 'connection' ? 'This changes direct access for ' : 'This changes access for '}
                            {bot.name} immediately. Reporting bots may also be affected.</T>
                    )}
                    {!!selected.description && <Disclosure title="Tool description">
                        <T select>{selected.description}</T>
                    </Disclosure>}
                    {busy ? <Pending focus>{checking ? 'Checking saved access…' : 'Saving tool access…'}</Pending> :
                        error ? <Recovery text={error} action={{ title: 'Reload tools', press: verify }} /> : dirty && (
                            <View style={[s.row, { flexWrap: 'wrap' }]}>
                                <Button title="Reset" press={() => setGrant(selected.grant)} />
                                <Button title="Save tool access" primary press={save} />
                            </View>
                        )}
                </ScrollView>
            ) : null}
            <View style={[s.fill, s.group, !!(selected || target) && { display: 'none' }]}>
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
                                {...{ bot, group, request, busy }}
                                apply={(rows) => {
                                    apply(rows)
                                    notify('Access saved for ' + bot.name + '.')
                                }}
                                lock={(value) => { if (value) notify(''); setBusy(value) }}
                                reload={reload}
                            />
                        )
                    }
                    renderItem={({ item: t }) =>
                        'tools' in t ? (
                            <Row
                                title={t.name}
                                wrap
                                detail={t.tools.length + ' tools'}
                                tag={t.tools.filter((tool) => tool.grant !== 'off').length + ' on'}
                                press={() => { notify(''); openGroup(t.id) }}
                            />
                        ) : (
                            <Row
                                ref={returning === t.toolId ? origin : undefined}
                                wrap
                                disabled={busy}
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
                                    notify('')
                                    remember(t.toolId)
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
            </View>
        </View>
    )
}
