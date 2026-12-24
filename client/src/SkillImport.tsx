import React, { useEffect, useState } from 'react'
import { Platform, View } from 'react-native'
import { Field } from './AutomationControls'
import { failure, type Request } from './client'
import { FocusTarget } from './Feedback'
import { ServiceScreen, useServiceAction } from './ServiceScreen'
import { Commit } from './SkillFacts'
import SkillReview from './SkillReview'
import { SkillLink } from './SkillCard'
import {
    mostPicked, type FoundSkill, type SkillImported, type SkillReview as Review, type SkillSource,
} from './importReview'
import type { ChosenSkillFile } from './skillImportFile'
import type { SkillDetail } from './skills'
import { Pressable } from './Pressable'
import { cardLayout, layout, useTheme } from './theme'
import { Button, Icon, Input, Problem, T, s } from './ui'

type Props = {
    request: Request
    space: string
    /** Reviewed at once, for a skill that an installed extension holds. */
    source?: SkillSource
    back: () => void
    backTitle?: string
    openSkill?: (id: string) => void
}

type Asked = { source: SkillSource; folders: string[]; name?: string }
type Shown = Asked & { review: Review; changed: boolean }

/** Brings in a skill from outside: read it, see all of it, then keep exactly what was seen. */
export default function SkillImport({ request, space, source, back, backTitle = 'Back to skills', openSkill }: Props) {
    const [shown, show] = useState<Shown>()
    const [kept, keep] = useState<SkillDetail[]>()
    const [failed, fail] = useState<{ text: string; again: () => void }>()
    const { busy, feedback, run } = useServiceAction()
    const start = React.useEffectEvent(() => { if (source) look({ source, folders: [] }) })
    useEffect(() => start(), [])

    function act<Result>(progress: string, send: () => Promise<Result>, accept: (value: Result) => void, again: () => void) {
        fail(undefined)
        void run(progress, send, accept, reason => {
            fail({ text: failure(reason), again })
            return ''
        })
    }
    async function read(asked: Asked): Promise<Shown> {
        const review = await request<Review>('reviewSkillImport', { ...asked.source, folders: asked.folders })
        return { ...asked, review, changed: false }
    }
    function look(asked: Asked) {
        act('Fetching the skill…', () => read(asked), show, () => look(asked))
    }
    function choose() {
        let asked: Asked | undefined
        act('Reading the file…', async () => {
            const chosen = await request<ChosenSkillFile | null>('chooseSkillFile')
            asked = chosen ? { source: { file: chosen.file }, name: chosen.name, folders: [] } : undefined
            return asked && read(asked)
        }, next => { if (next) show(next) }, () => asked ? look(asked) : choose())
    }
    function save({ review, ...asked }: Shown) {
        act('Importing…', () => request<SkillImported>('importSkills',
            { ...asked.source, folders: asked.folders, reviewed: review.reviewed }), result => {
            if (result.review) show({ ...asked, review: result.review, changed: true })
            else keep(result.skills)
        }, () => look(asked))
    }

    const problem = failed && <Problem text={failed.text} retry={failed.again} />
    const screen = { space, backTitle, back, busy }
    if (kept) return (
        <ServiceScreen {...screen} title="Import skill">
            <Imported {...{ kept, openSkill, back }} />
        </ServiceScreen>
    )
    if (!shown) return (
        <ServiceScreen {...screen} title="Import skill">
            {!source && <Ask busy={busy} choose={choose} look={link => look({ source: { link }, folders: [] })} />}
            {feedback}
            {problem}
        </ServiceScreen>
    )
    const { review, changed } = shown
    const from = shown.name ?? review.cameFrom
    const picking = !review.skills.length
    return (
        <ServiceScreen {...screen} title={picking ? 'Choose skills' : 'Review skill'}>
            {changed && <FocusTarget label="Nothing was imported">
                <Problem text="The source or this space’s skills changed after your review, so nothing was imported. Review it again." />
            </FocusTarget>}
            <View>
                <T select>From {from}</T>
                <Commit id={review.commit} />
            </View>
            {picking ? <Pick key={review.reviewed} found={review.found} busy={busy} cancel={back} feedback={<>{feedback}{problem}</>}
                pick={folders => look({ ...shown, folders })} /> : <>
                {review.skills.map(skill => <SkillReview key={skill.folder + review.reviewed} skill={skill} />)}
                {feedback}
                {problem}
                <View style={[s.row, { flexWrap: 'wrap' }]}>
                    <Button title="Cancel" disabled={busy} press={back} />
                    <Button title={review.skills.length === 1 ? 'Import skill' : 'Import skills'} primary disabled={busy}
                        press={() => save(shown)} />
                </View>
            </>}
        </ServiceScreen>
    )
}

function Ask({ busy, choose, look }: { busy: boolean; choose: () => void; look: (link: string) => void }) {
    const [link, enter] = useState('')
    const address = link.trim()
    return <>
        <T>You see everything in a skill before it is added to this space.</T>
        <View>
            <Field label="Link" value={link} onChangeText={enter} editable={!busy} autoCapitalize="none" autoCorrect={false}
                spellCheck={false} inputMode="url" onSubmitEditing={() => { if (address && !busy) look(address) }} />
            <T kind="sub">
                A public repository, a folder in one, a SKILL.md, or a .zip or .tar.gz. If a branch has a slash in its name,
                link to a commit instead.
            </T>
        </View>
        <Button title="Review skill" primary disabled={busy || !address} press={() => look(address)}
            style={{ alignSelf: 'flex-start' }} />
        <View>
            <Button title="Choose a file" mark="File" disabled={busy} press={choose} style={s.listAction} />
            <T kind="sub">A .zip, a .tar.gz or one SKILL.md from this device.</T>
        </View>
    </>
}

function Pick({ found, busy, pick, cancel, feedback }: {
    found: FoundSkill[]
    busy: boolean
    pick: (folders: string[]) => void
    cancel: () => void
    feedback: React.ReactNode
}) {
    const [picked, set] = useState<string[]>([])
    const [query, search] = useState('')
    const wanted = query.trim().toLowerCase()
    const rows = found.filter(({ folder, name, description }) =>
        [folder, name, description].join(' ').toLowerCase().includes(wanted))
    const full = picked.length >= mostPicked
    return <>
        <FocusTarget label={`${found.length} skills found`}>
            <T kind="name">{found.length} skills found</T>
            <T kind="sub">Choose the ones to review, up to {mostPicked} at a time.</T>
        </FocusTarget>
        {found.length > 10 && <Input label="Filter skills" value={query} onChangeText={search} />}
        <View>
            {rows.map(row => {
                const on = picked.includes(row.folder)
                return <PickRow key={row.folder} row={row} on={on} disabled={busy || !!row.problem || (full && !on)}
                    press={() => set(on ? picked.filter(folder => folder !== row.folder) : [...picked, row.folder])} />
            })}
            {!rows.length && <T>No matching skills.</T>}
        </View>
        {feedback}
        <View style={[s.row, { flexWrap: 'wrap' }]}>
            <Button title="Cancel" disabled={busy} press={cancel} />
            <Button title={picked.length > 1 ? `Review ${picked.length} skills` : 'Review skill'} primary
                disabled={busy || !picked.length} press={() => pick(picked)} />
        </View>
    </>
}

function PickRow({ row, on, disabled, press }: { row: FoundSkill; on: boolean; disabled: boolean; press: () => void }) {
    const c = useTheme()
    const name = row.name ?? row.folder
    const detail = row.problem ?? row.description
    return (
        <Pressable accessibilityRole="checkbox" accessibilityLabel={detail ? `${name}, ${detail}` : name} disabled={disabled}
            {...(Platform.OS === 'web' ? { 'aria-checked': on } : { accessibilityState: { checked: on, disabled } })}
            onPress={press} onKeyDown={(event) => {
                if (event.nativeEvent.key !== ' ' || disabled) return
                event.preventDefault()
                press()
            }} style={[s.item, { paddingHorizontal: 0, outlineColor: c.sub }]}>
            <View style={[s.center, { width: layout.icon, height: layout.icon, borderRadius: cardLayout.radius,
                borderWidth: cardLayout.focus, borderColor: on ? c.intent : c.edge }]}>
                {on && <View style={{ width: layout.gap, height: layout.gap, backgroundColor: c.intent }} />}
            </View>
            <View style={s.fill}>
                <T kind="name">{name}</T>
                {!!detail && <T kind="sub" color={row.problem ? c.error : undefined} lines={row.problem ? undefined : 2}>{detail}</T>}
            </View>
        </Pressable>
    )
}

function Imported({ kept, openSkill, back }: { kept: SkillDetail[] } & Pick<Props, 'openSkill' | 'back'>) {
    const words = kept.length === 1 ? 'Skill imported' : `${kept.length} skills imported`
    const unused = kept.every(skill => !skill.botIds.length)
    return <>
        <FocusTarget label={words}><T kind="chatName">{words}</T></FocusTarget>
        {unused && <T>No bot has {kept.length === 1 ? 'it' : 'them'} yet. Open a skill to switch it on for a bot.</T>}
        {kept.map(skill => openSkill ? <SkillLink key={skill.id} title={'Open ' + skill.name} press={() => openSkill(skill.id)} />
            : <T key={skill.id} kind="name">{skill.name}</T>)}
        <Button title="Done" press={back} style={{ alignSelf: 'flex-start' }} />
    </>
}
