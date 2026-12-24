import React, { useEffect, useRef, useState } from 'react'
import { View } from 'react-native'
import { type Bot, type Request } from './client'
import { GrantProblem, grantProblem, type CrewTool, type GrantWord } from './botToolGrants'
import { accessSummary, connectionGroup, connectionOptions, wholeConnection, type Assignment, type Changes } from './connectionAssignments'
import { groupLabels } from './toolGroups'
import type { CatalogTool } from './toolConnections'
import { useOptions } from './EditorChoices'
import { FocusTarget, Pending } from './Feedback'
import { Button, Face, Input, Problem, T, s } from './ui'
import { feedback, layout, useTheme } from './theme'

const pageSize = 4
type Entry = Assignment | { error: string }
type Entries = Record<string, Entry>

export function useConnectionAccess(request: Request, enabled: boolean, connection?: string, catalog?: CatalogTool[]) {
    const crew = useOptions<Bot[]>(request, 'bots', enabled ? {} : null)
    const [picked, pick] = useState<string[]>([])
    const [rows, setRows] = useState<Entries>({})
    const [query, search] = useState('')
    const [page, move] = useState(0)
    const [message, tell] = useState('')
    const [saving, work] = useState(false)
    const pending = useRef(false)
    const term = query.trim().toLowerCase()
    const matches = (crew.data ?? []).filter(b => [b.name, b.handle].some(v => v.toLowerCase().includes(term)))
        .sort((a, b) => a.name.localeCompare(b.name))
    const last = Math.max(0, Math.ceil(matches.length / pageSize) - 1)
    const start = Math.min(page, last) * pageSize
    const bots = matches.slice(start, start + pageSize)
    const drafts: [string, Assignment][] = []
    for (const { id } of crew.data ?? []) {
        const row = rows[id]
        if (row && 'changes' in row && Object.keys(row.changes).length) drafts.push([id, row])
    }
    function reset() {
        setRows(current => Object.fromEntries(Object.entries(current).map(([id, entry]) =>
            [id, 'group' in entry ? { ...entry, changes: {} } : entry])))
        pick([])
        tell('')
        search('')
        move(0)
    }
    const [source, setSource] = useState({ request, connection, catalog, enabled })
    if (source.request !== request || source.connection !== connection || source.catalog !== catalog || source.enabled !== enabled) {
        setSource({ request, connection, catalog, enabled })
        setRows({})
        tell('')
    }

    async function read(id: string): Promise<Entry> {
        try {
            if (!connection || !catalog) throw new GrantProblem('Discover tools before assigning access.')
            const tools = await request<CrewTool[]>('tools', { bot: id, connection })
            const group = connectionGroup(connection, catalog, tools)
            return { group, changes: {} }
        } catch (error) {
            return { error: error instanceof GrantProblem ? error.message : 'Couldn’t load access. Try again.' }
        }
    }

    // Never fan out over the crew. Include explicit picks from the add form before enabling Save.
    const ids = JSON.stringify([...new Set([...picked, ...bots.map(b => b.id)])])
    const picks = useRef(picked)
    picks.current = picked
    const [attempt, retry] = useState(0)
    const workers = useRef([Promise.resolve(), Promise.resolve()])
    useEffect(() => {
        if (!enabled || !connection || !catalog?.length) return
        let active = true
        const queue: string[] = JSON.parse(ids)
        async function load() {
            while (active && queue.length) {
                const id = queue.shift()!
                if (rows[id] && !('error' in rows[id])) continue
                const entry = await read(id)
                if (!active) return
                if ('group' in entry && picks.current.includes(id) && accessSummary(entry.group.tools) === 'Off') {
                    entry.changes = wholeConnection(entry.group.tools, 'ask')
                }
                setRows(current => ({ ...current, [id]: entry }))
            }
        }
        const start = () => {
            // A page change can abandon queued work, but its in-flight reads still occupy their slots.
            workers.current = workers.current.map(worker => worker.then(load))
        }
        const delay = term ? setTimeout(start, feedback.step) : undefined
        if (!term) start()
        return () => { active = false; clearTimeout(delay) }
    }, [request, enabled, connection, catalog, ids, attempt])

    useEffect(() => {
        if (picked.length && picked.every(id => rows[id] && 'group' in rows[id])) pick([])
    }, [picked, rows])

    function change(id: string, changes: Changes) {
        tell('')
        const entry = rows[id]
        if ('group' in entry) setRows(current => ({ ...current, [id]: { ...entry, changes } }))
    }

    async function save() {
        if (pending.current || !enabled || !drafts.length) return
        pending.current = true
        work(true)
        tell('')
        const failures: string[] = []
        try {
            for (const [id, entry] of drafts) {
                const { group, changes } = entry
                try {
                    const result = await request<CrewTool[]>('grantGroup', {
                        bot: id, group: group.id, reviewed: group.tools, changes,
                    })
                    const updates = new Map(result.map(t => [t.toolId, t]))
                    const tools = group.tools.map(t => updates.get(t.toolId) ?? t)
                    setRows(current => ({ ...current, [id]: { group: { ...group, tools }, changes: {} } }))
                } catch {
                    failures.push(crew.data?.find(bot => bot.id === id)?.name ?? id)
                    // A lost response might hide a committed write. Only retain a draft against an identical snapshot.
                    const latest = await read(id)
                    if ('group' in latest && JSON.stringify(latest.group.tools) === JSON.stringify(group.tools)) {
                        latest.changes = changes
                    }
                    setRows(current => ({ ...current, [id]: latest }))
                }
            }
            pick([])
            if (failures.length) {
                tell('Couldn’t confirm access for ' + failures.join(', ') + '. Check saved access before trying again.')
                return
            }
            tell('Bot access saved.')
        } finally {
            pending.current = false
            work(false)
        }
    }
    return {
        crew, bots, page, last, move, query, search, picked, pick, rows, change, saving, save, message, reset, drafts,
        loadingPicks: !!connection && picked.some(id => !rows[id] || 'error' in rows[id]),
        retry: () => retry(n => n + 1),
    }
}

export type Access = ReturnType<typeof useConnectionAccess>

export function ConnectionAccess({ access, catalog, disabled }: {
    access: Access
    catalog?: CatalogTool[]
    disabled: boolean
}) {
    const c = useTheme()
    const [advanced, expand] = useState('')
    const [width, measure] = useState(0)
    const inline = c.settings && width >= c.settings.inline
    const review = new Set(catalog?.filter(t => t.needsReview).map(t => t.id))
    const { crew, bots, rows, picked, pick, query, page, last, move, loadingPicks } = access
    const listed = catalog?.filter(t => t.state === 'available')
    const more = (crew.data?.length ?? 0) > pageSize
    const selected = new Set([...picked, ...access.drafts.map(([id]) => id)])
    const hidden = crew.data?.filter(b => selected.has(b.id) && !bots.includes(b)) ?? []
    if (crew.data && !crew.data.length) return <View style={s.group}>
        <T kind="name">Bot access</T>
        <T>Add a bot in Crew to give it access.</T>
    </View>
    return <View onLayout={event => measure(event.nativeEvent.layout.width)}
        style={c.settings ? { gap: layout.inset } : s.group}>
        <View style={s.row}>
            <View style={s.fill}><T kind={c.settings ? 'chatName' : 'name'}>Bot access</T></View>
            {listed && <T kind="sub">{listed.length === 1 ? '1 current tool' : listed.length + ' current tools'}</T>}
        </View>
        <T kind="sub">{listed ? 'Choose access for all current tools. Each tool keeps its approval and parent limits. New tools stay off.'
            : 'Choose bots now. Confirm access after discovery.'} Ask follows each bot’s approval settings. Some actions may run without asking.</T>
        {listed?.some(t => t.needsReview) && <T color={c.warning}>Changed tools stay blocked until reviewed for all bots.</T>}
        {catalog?.some(t => t.state !== 'available') && <T kind="sub">Unavailable tools stay unchanged.</T>}
        {crew.loading ? <Pending>Loading bots…</Pending> : crew.notice}
        {more && <Input label="Find a bot" value={query} autoCapitalize="none" editable={!disabled}
            onChangeText={value => { access.search(value); move(0) }} />}
        {crew.data && !bots.length && <T>No matching bots. Try another name.</T>}
        {!!hidden.length && <T kind="sub">Also selected for changes — {hidden.map(bot => bot.name).join(', ')}</T>}
        {bots.map(bot => {
            const entry = rows[bot.id]
            const assignment = entry && 'group' in entry ? entry : undefined
            const tools = assignment?.group.tools ?? []
            const changes = assignment?.changes ?? {}
            const saved = accessSummary(tools)
            const choice = !catalog ? picked.includes(bot.id) ? 'Ask' : 'Off' : accessSummary(tools, changes)
            const open = advanced === bot.id
            const dirty = !!Object.keys(changes).length
            const name = bot.name + ', ' + bot.handle
            const beside = inline || !assignment
            const identity = <>
                <Face bot={bot} size={c.settings?.target} />
                <View style={s.fill}>
                    <T kind="name" lines={2}>{bot.name}</T>
                    <T kind="sub" one>{bot.handle}</T>
                    {assignment && (choice === 'Custom' || choice === 'Unavailable') && <T kind="sub">{choice}</T>}
                    {dirty && <T kind="sub">Saved as {saved}</T>}
                </View>
            </>
            return <View key={bot.id} style={s.group}>
                <View style={[beside ? s.row : s.group, { backgroundColor: c.panel, borderRadius: s.button.borderRadius },
                    catalog && { padding: inline ? layout.inset : layout.gap }]}>
                    {!catalog ? <Button title={name + ', ' + choice} active={choice === 'Ask'}
                        style={[s.item, s.fill]} disabled={disabled}
                        press={() => pick(choice === 'Off' ? [...picked, bot.id] : picked.filter(id => id !== bot.id))}>
                        {identity}
                        <T color={choice === 'Off' ? c.sub : c.live}>{choice}</T>
                    </Button> : <>
                        <View style={[s.row, beside && s.fill]}>{identity}</View>
                        {assignment ? <View style={[s.row, { flexWrap: 'wrap', justifyContent: 'space-between' }]}>
                            <View style={[s.row, { flexWrap: 'wrap' }]}>
                                {connectionOptions(assignment).map(option =>
                                    <Button key={option.choice} title={name + ', ' + groupLabels[option.choice]}
                                        label={groupLabels[option.choice]} active={option.active}
                                        disabled={disabled || option.disabled || option.active}
                                        press={() => access.change(bot.id, option.changes)} />)}
                            </View>
                            <Button title={'Advanced for ' + name} label="Advanced" expanded={open}
                                style={open && { backgroundColor: c.over }}
                                disabled={disabled} press={() => expand(open ? '' : bot.id)} />
                        </View> : <T kind="sub">{entry ? 'Unavailable' : 'Loading…'}</T>}
                    </>}
                </View>
                {entry && 'error' in entry && <>
                    <Problem text={entry.error} />
                    <Button title="Reload access" disabled={disabled} press={access.retry} />
                </>}
                {assignment && open && <View style={inline ? s.inset : s.group}>
                    <T kind="name">Tools for {bot.name}</T>
                    {tools.map(tool => <View key={tool.toolId} style={s.group}>
                        <T>{tool.title}</T>
                        {tool.name !== tool.title && <T kind="mono" one select>{tool.name}</T>}
                        {(tool.needsReview || review.has(tool.toolId)) &&
                            <T color={c.warning}>Needs review</T>}
                        {tool.state !== 'available' ? <T kind="sub">Unavailable. Saved as {tool.grant}.</T> :
                            <GrantChoices identifier={tool.name} tool={tool} value={changes[tool.toolId] ?? tool.grant} disabled={disabled}
                                choose={grant => {
                                    const next = { ...changes }
                                    if (grant === tool.grant) delete next[tool.toolId]
                                    else next[tool.toolId] = grant
                                    access.change(bot.id, next)
                                }} />}
                    </View>)}
                </View>}
            </View>
        })}
        {more && last > 0 && <View style={[s.row, { flexWrap: 'wrap' }]}>
            <Button title="Previous bots" disabled={disabled || !page} press={() => move(page - 1)} />
            <T>{page + 1} of {last + 1}</T>
            <Button title="Next bots" disabled={disabled || page >= last} press={() => move(page + 1)} />
        </View>}
        {loadingPicks && <T>Check access for the bots you chose before saving.</T>}
        {!!access.message && <FocusTarget key={access.message} label={access.message}>
            <View accessibilityLiveRegion="polite">
                <T color={access.message === 'Bot access saved.' ? c.live : c.warning}>{access.message}</T>
            </View>
        </FocusTarget>}
    </View>
}

export function AccessSummary({ access }: { access: Access }) {
    const c = useTheme()
    const count = access.drafts.length
    if (!count) return null
    const changes = access.drafts.flatMap(([, row]) => Object.values(row.changes))
    const summary = (['ask', 'allow', 'off'] as const).flatMap(grant => {
        const total = changes.filter(change => change === grant).length
        return total ? [total + (total === 1 ? ' change to ' : ' changes to ') + groupLabels[grant]] : []
    })
    return <View accessibilityLiveRegion="polite">
        <T>{count === 1 ? '1 bot' : count + ' bots'} — {summary.join(', ')}</T>
        <T kind="sub">Direct access changes immediately. Reporting bots may be affected.</T>
        {changes.includes('allow') && <T color={c.warning}>Allowed tools may run without asking. Rules still apply.</T>}
    </View>
}

export function GrantChoices({ tool, value, disabled, choose, identifier }: {
    identifier?: string
    tool: CrewTool
    value: string
    disabled: boolean
    choose: (grant: GrantWord) => void
}) {
    return <>
        <View style={[s.row, { flexWrap: 'wrap' }]}>
            {(['off', 'ask', 'allow'] as const).map(grant =>
                <Button key={grant} title={identifier ? identifier + ', ' + groupLabels[grant] : groupLabels[grant]}
                    label={groupLabels[grant]} active={value === grant}
                    disabled={disabled || (tool.state !== 'available' && grant !== 'off') || !!grantProblem(tool, grant)}
                    press={() => choose(grant)} />)}
        </View>
        {tool.ceiling !== 'allow' && <T kind="sub">{grantProblem(tool, 'allow')}</T>}
        {tool.alwaysAsks && <T kind="sub">This tool always needs approval.</T>}
    </>
}
