import React, { useState } from 'react'
import { View, useWindowDimensions } from 'react-native'
import { Confirmation, Field, useDraftExit } from './AutomationControls'
import { failure, type Bot, type Request } from './client'
import { useOptions } from './EditorChoices'
import { Disclosure, FocusTarget, Pending } from './Feedback'
import { ServiceScreen, useServiceAction } from './ServiceScreen'
import { BotNeeds, SkillFacts } from './SkillFacts'
import SkillImport from './SkillImport'
import {
    botsWith,
    descriptionLimit,
    keysNeeded,
    originLine,
    removalWarning,
    skillCount,
    skillName,
    skillNeeds,
    type SkillDetail,
    type SkillLibrary,
    type SkillSummary,
} from './skills'
import { layout, useTheme } from './theme'
import { Button, Face, Icon, SettingSwitch, T, s } from './ui'
import type { Guard } from './useEditorExit'

type LibraryProps = {
    request: Request
    space: string
    manage: boolean
    beforeLeave: Guard
}

type Props = LibraryProps & {
    skill?: string
    backToChat?: () => void
}

export default function Skills({ request, space, manage, beforeLeave, skill, backToChat }: Props) {
    const c = useTheme()
    const list = useOptions<SkillLibrary>(request, 'skills', {})
    const [open, show] = useState<string | undefined>(skill)
    const [adding, add] = useState(false)
    const [importing, bring] = useState(false)
    const [expanded, expand] = useState<string>()
    const [removing, ask] = useState<{ skill: SkillSummary; bots: string[] }>()
    const { busy, feedback, run } = useServiceAction()
    const [receipt, report] = useState('')
    const library = list.data ?? list.previous
    const limit = library?.maxCharacters ?? null
    function back() {
        show(undefined)
        add(false)
        bring(false)
        list.refresh()
    }
    if (adding && manage)
        return <Editor {...{ request, space, limit, beforeLeave }} back={back} />
    if (importing && manage)
        return <SkillImport {...{ request, space, back }} openSkill={id => { bring(false); show(id) }} />
    if (open)
        return <Opened key={open} {...{ request, space, limit, manage, beforeLeave }} id={open} back={back} />
    function act<T>(progress: string, send: () => Promise<T>, accept: (value: T) => void) {
        report('')
        expand(undefined)
        void run(progress, send, accept, failure)
    }
    function review(item: SkillSummary) {
        act('Checking which bots have it…', async () => {
            const [detail, bots] = await Promise.all([
                request<SkillDetail>('skill', { skill: item.id }), request<Bot[]>('bots'),
            ])
            return bots.filter(bot => detail.botIds.includes(bot.id)).map(bot => bot.name)
        }, bots => ask({ skill: item, bots }))
    }
    function remove(item: SkillSummary) {
        ask(undefined)
        act('Removing skill…', () => request('removeSkill', { skill: item.id }), () => {
            report('Removed ' + item.name + '.')
            list.refresh()
        })
    }
    return (
        <ServiceScreen space={space} title="Skills" back={backToChat} backTitle="Back to conversation"
            refreshTitle="Reload skills" refresh={list.data ? () => { report(''); list.refresh() } : undefined}>
            {removing && <Confirmation title={'Remove ' + removing.skill.name + '?'}
                summary={removalWarning(removing.bots) ?? 'No bot has this skill.'} action="Remove" danger busy={false}
                cancel={() => ask(undefined)} confirm={() => remove(removing.skill)} />}
            {feedback}
            {!!receipt && <View accessibilityLiveRegion="polite"><T>{receipt}</T></View>}
            {list.loading && !library ? <Pending>Loading skills…</Pending> : list.notice && !list.loading ? list.notice : null}
            {library && <>
                {!library.skills.length && <View>
                    <T kind="name">No skills yet</T>
                    <T>A skill is a how-to you write once and give to any bot.</T>
                </View>}
                {manage && <View style={[s.row, { flexWrap: 'wrap' }]}>
                    <Button title="New skill" mark="Plus" primary disabled={busy} press={() => add(true)} />
                    <Button title="Import skill" disabled={busy} press={() => bring(true)} />
                </View>}
                {library.skills.map(item => <View key={item.id}>
                    <View style={s.row}>
                        <Button title={[item.name, item.description, ...rowFacts(item)].join(', ')}
                            press={() => show(item.id)} disabled={busy}
                            style={[s.item, s.fill, { justifyContent: 'flex-start', paddingHorizontal: 0 }]}>
                            <View style={s.fill}>
                                <T kind="name" one>{item.name}</T>
                                <T kind="sub" one>{item.description}</T>
                                {rowFacts(item).map(fact => <T key={fact} kind="sub"
                                    color={fact === keysNeeded(item.missingKeys) ? c.warning : undefined}>{fact}</T>)}
                            </View>
                        </Button>
                        <Button title={'More for ' + item.name} icon="…" expanded={expanded === item.id} disabled={busy}
                            press={() => expand(expanded === item.id ? undefined : item.id)} />
                    </View>
                    {expanded === item.id && <View style={[s.row, { flexWrap: 'wrap' }]}>
                        <Button title={'Download ' + item.name} label="Download" mark="File"
                            press={() => act('Preparing the file…', () =>
                                request<string>('downloadSkill', { skill: item.id }), report)} />
                        {manage && <>
                            <Button title={'Edit ' + item.name} label="Edit" mark="Pencil"
                                press={() => { expand(undefined); show(item.id) }} />
                            <Button title={'Remove ' + item.name} label="Remove" mark="Trash" destructive
                                press={() => review(item)} />
                        </>}
                    </View>}
                </View>)}
                {manage && <BotProposals {...{ request, library }} changed={list.refresh} />}
            </>}
        </ServiceScreen>
    )
}

function rowFacts({ origin, trusted, missingKeys, botCount }: SkillSummary) {
    return [originLine(origin), trusted ? undefined : 'Reference material', keysNeeded(missingKeys), botsWith(botCount)]
        .filter(fact => fact !== undefined)
}

/** With this off, no bot is offered the tools that propose a skill and no review looks for fixes. */
function BotProposals({ request, library, changed }: { request: Request; library: SkillLibrary; changed: () => void }) {
    const { busy, feedback, run } = useServiceAction()
    const { botsMayPropose, botsMayProposeAllowed } = library
    return (
        <View style={s.group}>
            <View style={s.row}>
                <View style={s.fill}>
                    <T kind="name">Let bots propose skills</T>
                    <T kind="sub">{botsMayProposeAllowed
                        ? 'A bot with the tool Propose a skill can offer one, or a fix after a conversation goes quiet. Nothing is saved until an owner or admin approves the exact words.'
                        : 'This server does not let bots propose skills.'}</T>
                </View>
                <SettingSwitch accessibilityLabel="Let bots propose skills" value={botsMayPropose && botsMayProposeAllowed}
                    disabled={busy || !botsMayProposeAllowed}
                    onValueChange={on => run('Saving…', () => request('letBotsPropose', { on }), changed, failure)} />
            </View>
            {feedback}
        </View>
    )
}

type OpenedProps = LibraryProps & {
    id: string
    limit: number | null
    back: () => void
}

function Opened({ id, request, space, limit, manage, beforeLeave, back }: OpenedProps) {
    const detail = useOptions<SkillDetail>(request, 'skill', { skill: id })
    const skill = detail.data
    if (skill && manage) return <Editor {...{ request, space, limit, beforeLeave, back }} saved={skill} />
    return (
        <ServiceScreen space={space} title={skill?.name ?? 'Skill'} back={back} backTitle="Back to skills">
            {detail.loading ? <Pending>Loading skill…</Pending> : detail.notice}
            {skill && <Reading skill={skill} request={request} />}
        </ServiceScreen>
    )
}

function Reading({ skill, request }: { skill: SkillDetail; request: Request }) {
    const { busy, feedback, run } = useServiceAction()
    const [receipt, report] = useState('')
    return <>
        <SkillFacts skill={skill} />
        <T kind="name">When to use it</T>
        <T select>{skill.description}</T>
        <T kind="name">Steps</T>
        <T select>{skill.steps}</T>
        {feedback}
        {!!receipt && <View accessibilityLiveRegion="polite"><T>{receipt}</T></View>}
        <Button title="Download skill" mark="File" disabled={busy} style={{ alignSelf: 'flex-start' }}
            press={() => run('Preparing the file…', () => request<string>('downloadSkill', { skill: skill.id }),
                report, failure)} />
    </>
}

type EditorProps = {
    request: Request
    space: string
    limit: number | null
    saved?: SkillDetail
    beforeLeave: Guard
    back: () => void
}

function Editor({ request, space, limit, saved, beforeLeave, back }: EditorProps) {
    const c = useTheme()
    const { height } = useWindowDimensions()
    const [width, measure] = useState(0)
    const split = c.settings && width >= c.settings.twoColumns
    // With room for two short fields, keep the full measure for the steps below.
    const paired = c.settings && !split && width >= c.settings.pairedFields
    const stepsHeight = split ? c.settings?.steps : paired ? c.settings?.stepsBelow : undefined
    const [current, keep] = useState(saved)
    const [name, setName] = useState(saved?.name ?? '')
    const [description, describe] = useState(saved?.description ?? '')
    const [steps, write] = useState(saved?.steps ?? '')
    const [done, finish] = useState(false)
    const { busy, feedback, run } = useServiceAction()
    const dirty = name !== (current?.name ?? '') || description !== (current?.description ?? '') ||
        steps !== (current?.steps ?? '')
    const { close, prompt } = useDraftExit({ guard: beforeLeave, busy, cancel: back }, dirty)
    const fields = { name, description, steps }
    const needs = skillNeeds(fields)
    const count = skillCount(fields, limit, current)
    function change(set: (text: string) => void) {
        return (text: string) => {
            finish(false)
            set(text)
        }
    }
    function save() {
        finish(false)
        void run('Saving skill…', () => request<SkillDetail>(current ? 'updateSkill' : 'createSkill',
            { ...fields, ...(current ? { skill: current.id } : {}) }), value => {
            keep(value)
            setName(value.name)
            describe(value.description)
            write(value.steps)
            finish(true)
        }, failure)
    }
    return (
        <ServiceScreen columns space={space} title={current ? 'Edit ' + current.name : 'New skill'} back={close}
            backTitle="Back to skills">
            {prompt}
            {current && <SkillFacts skill={current} />}
            <View onLayout={event => measure(event.nativeEvent.layout.width)}
                style={{ flexDirection: split ? 'row' : 'column', gap: split ? layout.gutter : layout.inset }}>
                <View style={{ width: split ? '34%' : '100%', gap: c.settings?.inset.gap ?? layout.inset,
                    flexDirection: paired ? 'row' : 'column' }}>
                    <View style={[c.settings && s.group, paired && { width: '40%' }]}>
                        <Field label="Name" value={name} onChangeText={change(text => setName(skillName(text)))} editable={!busy}
                            autoCapitalize="none" autoCorrect={false} spellCheck={false} />
                        <T kind="sub">
                            Lowercase letters, numbers and hyphens. People type @{name || 'name'} to use it.
                        </T>
                    </View>
                    <View style={[c.settings && s.group, paired && s.fill]}>
                        <Field label="When to use it" multiline value={description} onChangeText={change(describe)}
                            editable={!busy} maxLength={descriptionLimit}
                            style={{ minHeight: split ? c.settings?.description : c.settings?.shortDescription ?? layout.target * 2,
                                textAlignVertical: 'top' }} />
                        <T kind="sub">A bot reads this to decide whether to load the skill.</T>
                    </View>
                </View>
                <View style={split && s.fill}>
                    <Field label="Steps" multiline value={steps} onChangeText={change(write)} editable={!busy}
                        style={{ height: stepsHeight ?? Math.max(s.rail.width, height * 0.4), textAlignVertical: 'top' }} />
                    {count && <T kind="sub" color={count.over ? c.error : undefined}>
                        {count.used.toLocaleString()} of {count.limit.toLocaleString()} characters
                    </T>}
                </View>
            </View>
            {feedback}
            {done && !dirty && <FocusTarget label="Skill saved"><T>Skill saved.</T></FocusTarget>}
            {needs && <View accessibilityLiveRegion="polite"><T kind="sub">{needs}</T></View>}
            <View style={[s.row, { flexWrap: 'wrap' }, c.settings && { justifyContent: 'flex-end' }]}>
                <Button title="Cancel" disabled={busy} press={close} />
                <Button title="Save skill" primary disabled={busy || !!needs || !dirty} press={save} />
            </View>
            {current && <SkillBots key={current.id} request={request} skill={current} />}
        </ServiceScreen>
    )
}

function SkillBots({ request, skill }: { request: Request; skill: SkillDetail }) {
    const [on, set] = useState(skill.botIds)
    return (
        <Disclosure title={`Bots with this skill (${on.length})`}>
            <BotSwitches request={request} skill={skill} on={on} set={set} />
        </Disclosure>
    )
}

function BotSwitches({ request, skill, on, set }: {
    request: Request
    skill: SkillDetail
    on: string[]
    set: (ids: string[]) => void
}) {
    const bots = useOptions<Bot[]>(request, 'bots', {})
    const { busy, feedback, run } = useServiceAction()
    if (!bots.data) return bots.notice
    if (!bots.data.length) return <T>Add a bot in Crew, then switch this skill on for it.</T>
    return <>
        {feedback}
        {bots.data.map(bot => {
            const has = on.includes(bot.id)
            return (
                <View key={bot.id} style={s.group}>
                    <View style={s.row}>
                        <Face bot={bot} size={32} />
                        <View style={s.fill}><T one>{bot.name}</T></View>
                        <SettingSwitch accessibilityLabel={skill.name + ' for ' + bot.name} disabled={busy} value={has}
                            onValueChange={next => run('Saving…', () =>
                                request('switchSkill', { bot: bot.id, skill: skill.id, on: next }),
                                () => set(next ? [...on, bot.id] : on.filter(id => id !== bot.id)), failure)} />
                    </View>
                    {has && skill.origin.source === 'import' && <BotNeeds {...{ request, bot }} skill={skill.id} />}
                </View>
            )
        })}
    </>
}
