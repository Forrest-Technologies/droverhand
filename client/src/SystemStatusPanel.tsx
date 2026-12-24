import { Pending } from './Feedback'
import React, { useState } from 'react'
import { View } from 'react-native'
import { openExternal } from './bridge'
import type { Request } from './client'
import type { PolicyStatus, StatusReport, StatusRow } from './systemStatus'
import { useOptions } from './EditorChoices'
import { useTheme } from './theme'
import { Button, Input, Problem, T, s } from './ui'

const guides = 'https://github.com/Forrest-Technologies/droverhand/blob/develop/docs/self-hosting.md#'

export default function SystemStatus({ request, manage }: { request: Request; manage: boolean }) {
    const policy = useOptions<PolicyStatus>(request, 'policyStatus', {})
    const health = useOptions<StatusReport>(request, 'spaceStatus', manage ? {} : null)
    const report = health.data ?? health.previous
    const rules = policy.data ?? policy.previous
    const [query, search] = useState('')
    return (
        <>
            <View style={s.row}>
                <View style={s.fill}>
                    <T kind="sub">{manage
                        ? 'Refreshing reads saved observations. It won’t test any connections.'
                        : 'Only space owners and admins can see health checks.'}</T>
                </View>
                <Button title="Refresh status" icon="↻" disabled={health.loading || policy.loading}
                    press={() => {
                        policy.refresh()
                        if (manage) health.refresh()
                    }} />
            </View>
            {manage && health.loading && <Pending>{report ? 'Refreshing saved checks…' : 'Loading health checks…'}</Pending>}
            {manage && (report ? <>
                    <Checks title="Space connections" rows={report.rows.filter(row => row.area === 'space')} />
                    {report.serverRowsShown
                        ? <Checks title="Server health" rows={report.rows.filter(row => row.area === 'server')} />
                        : <T kind="sub">Server policy hides server health checks in this space.</T>}
                </> : !health.loading && health.notice)}
            <T kind="chatName">Server policy</T>
            {policy.loading && <Pending>{rules ? 'Refreshing saved policy…' : 'Loading server policy…'}</Pending>}
            {rules ? <Rules policy={rules} {...{ query, search }} /> : !policy.loading && policy.notice}
        </>
    )
}

function Checks({ title, rows }: { title: string; rows: StatusRow[] }) {
    const c = useTheme()
    const labels = { ok: 'OK', warning: 'Warning', problem: 'Problem', off: 'Off' }
    const colors = { ok: c.success, warning: c.warning, problem: c.error, off: c.sub }
    const [failed, fail] = useState(false)
    return (
        <>
            <T kind="chatName">{title}</T>
            {!rows.length && <T kind="sub">No checks reported.</T>}
            {rows.map((row, index) => (
                <View key={index} style={[s.panel, { backgroundColor: c.panel }]}>
                    <View style={s.row}>
                        <View style={s.fill}><T kind="name">{row.name}</T></View>
                        <T color={colors[row.state]}>{labels[row.state]}</T>
                    </View>
                    <T>{row.summary}</T>
                    {row.checkedAt && <T kind="sub">Checked {new Date(row.checkedAt).toLocaleString()}</T>}
                    {row.guide && <Button title={'Open the guide: ' + row.name}
                        style={{ alignSelf: 'flex-start', paddingHorizontal: 0 }} press={() => {
                            fail(false)
                            openExternal(guides + row.guide).catch(() => fail(true))
                        }}>
                        <T kind="name" color={c.intent}>Open the guide</T>
                    </Button>}
                    {row.guide && failed && <Problem text="The guide could not be opened. Try again." />}
                </View>
            ))}
        </>
    )
}

function Rules({ policy, query, search }: {
    policy: PolicyStatus
    query: string
    search: (value: string) => void
}) {
    const c = useTheme()
    const matches = policy.rules.filter(row =>
        [row.rule, row.setting, row.enforcedBy].join(' ').toLowerCase().includes(query.trim().toLowerCase()),
    )
    return (
        <>
            <T>Preset: {policy.preset.replaceAll('_', ' ')}</T>
            {!policy.rules.length ? <T kind="sub">No policy rules reported.</T> : <>
                <Input label="Filter policy rules" placeholder="Filter policy rules" value={query} onChangeText={search}
                    autoCapitalize="none" autoCorrect={false} />
                {!matches.length && <T>No matching rules. Try a different search.</T>}
                {matches.map(row => (
                    <View key={row.rule} style={[s.group, {
                        borderTopColor: c.line, borderTopWidth: s.bar.borderBottomWidth, paddingTop: s.group.gap,
                    }]}>
                        <T kind="mono" one select>{row.rule}</T>
                        <T select>{row.setting}</T>
                        <T kind="sub" color={row.isEnforced ? c.sub : c.warning}>
                            {row.isEnforced ? 'Enforced by ' : 'Not enforced. '}{row.enforcedBy}
                        </T>
                    </View>
                ))}
            </>}
        </>
    )
}
