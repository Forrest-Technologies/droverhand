import React from 'react'
import { Platform, View } from 'react-native'
import type { Bot, Project, Request } from './client'
import { Field } from './AutomationControls'
import { useOptions } from './EditorChoices'
import { tooltip } from './findPlatform'
import { Badge, Floating, Select } from './KnowledgePieces'
import {
    dateChoices, dayProblem, filterChips, senderChoices, type Named, type SearchDate, type SearchFilters,
} from './searchFilters'
import { cardLayout, layout, useTheme } from './theme'
import { Button, Icon, SettingSwitch, T, s } from './ui'

type Props = { filters: SearchFilters; change: (filters: SearchFilters) => void }

/** What is narrowing the search. Each one can go on its own, also while the filters are closed. */
export function FilterChips({ filters, change, removed }: Props & { removed: () => void }) {
    const c = useTheme()
    const chips = filterChips(filters)
    if (!chips.length) return null
    return (
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: layout.small }}>
            {chips.map(({ key, label, without }) => (
                <View key={key} style={{ flexDirection: 'row', alignItems: 'center', maxWidth: '100%', backgroundColor: c.over,
                    borderRadius: cardLayout.radius, paddingLeft: layout.gap }}>
                    <View style={{ flexShrink: 1 }}><T kind="sub" color={c.ink} one>{label}</T></View>
                    <Button title={`Remove ${label} filter`} ref={node => tooltip(node, `Remove ${label} filter`)}
                        style={{ paddingHorizontal: 0 }} press={() => {
                            change(without)
                            removed()
                        }}>
                        <Icon name="Close" color={c.sub} size={layout.smallIcon} />
                    </Button>
                </View>
            ))}
        </View>
    )
}

export function FilterPanel({ filters, change, bots, request }: Props & { bots: Bot[]; request: Request }) {
    const projects = useOptions<Project[]>(request, 'projects', {})
    const set = (part: Partial<SearchFilters>) => change({ ...filters, ...part })
    const listed = projects.data ?? (filters.project ? [filters.project] : [])
    return (
        <View style={{ gap: layout.inset }}>
            <Part title="Bot"><BotChoice bots={bots} chosen={filters.bots} choose={bots => set({ bots })} /></Part>
            <Part title="Project">
                {projects.notice}
                <Select title="Project" value={filters.project?.id ?? ''}
                    choices={[{ id: '', name: 'Any project' }, ...listed.map(({ id, name }) => ({ id, name }))]}
                    choose={id => {
                        const project = listed.find(project => project.id === id)
                        set({ project: project && { id, name: project.name } })
                    }} />
            </Part>
            <Part title="Date">
                <Select title="Date" value={filters.date} choices={dateChoices} choose={date => set({ date: date as SearchDate })} />
            </Part>
            {filters.date === 'custom' && <>
                <Day label="Since" value={filters.since} change={since => set({ since })} />
                <Day label="Until" value={filters.until} change={until => set({ until })} />
            </>}
            <Part title="From">
                <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: layout.small }}
                    {...(Platform.OS === 'web' ? { role: 'group' as const, 'aria-label': 'From' } : {})}>
                    {senderChoices.map(({ title, value }) => (
                        <Button key={title} title={title} active={filters.from === value} press={() => set({ from: value })} />
                    ))}
                </View>
            </Part>
            <View style={s.row}>
                <View style={s.fill}><T>Mine only</T></View>
                <SettingSwitch accessibilityLabel="Mine only" value={filters.mine} onValueChange={mine => set({ mine })} />
            </View>
        </View>
    )
}

function Part({ title, children }: { title: string; children: React.ReactNode }) {
    return <View style={{ gap: layout.small }}><T kind="name">{title}</T>{children}</View>
}

function Day({ label, value, change }: { label: string; value: string; change: (value: string) => void }) {
    const c = useTheme()
    const problem = dayProblem(value)
    return (
        <View style={{ gap: layout.small }}>
            <Field label={label} value={value} onChangeText={change} placeholder="YYYY-MM-DD" autoCorrect={false}
                keyboardType="numbers-and-punctuation" />
            {problem && <View accessibilityLiveRegion="polite"><T kind="sub" color={c.error}>{problem}</T></View>}
        </View>
    )
}

function BotChoice({ bots, chosen, choose }: { bots: Bot[]; chosen: Named[]; choose: (bots: Named[]) => void }) {
    const c = useTheme()
    const words = chosen.length ? chosen.map(bot => bot.name).join(', ') : 'Any bot'
    return (
        <Floating start title={'Bot, ' + words} style={[s.row, { justifyContent: 'flex-start', backgroundColor: c.card,
            borderWidth: layout.line, borderColor: c.edge }]}
        button={<>
            <View style={s.fill}><T kind="name" one>{words}</T></View>
            <View style={{ transform: [{ rotate: '90deg' }] }}><Icon name="Next" color={c.sub} size={layout.smallIcon} /></View>
        </>}>
            {() => bots.map(({ id, name }) => {
                const on = chosen.some(bot => bot.id === id)
                return (
                    <Button key={id} title={name} active={on} style={[s.row, { justifyContent: 'flex-start', paddingHorizontal: layout.gap }]}
                        press={() => choose(on ? chosen.filter(bot => bot.id !== id) : [...chosen, { id, name }])}>
                        <View style={s.fill}><T kind="name" lines={2}>{name}</T></View>
                        {on && <Badge>Chosen</Badge>}
                    </Button>
                )
            })}
        </Floating>
    )
}
