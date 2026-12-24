import React, { useState } from 'react'
import { View } from 'react-native'
import { failure, type Message } from './client'
import { messagePreview } from './messageReading'
import { useServiceAction } from './ServiceScreen'
import SkillCard, { Outcome, SkillLink } from './SkillCard'
import { cannotSave, outcome, type SkillFix } from './skillProposals'
import type { SkillFields } from './skills'
import { cardLayout, layout, useTheme } from './theme'
import { Button, Icon, T, s } from './ui'
import type { SkillFixes } from './useSkillFixes'

type Props = {
    fix: SkillFix
    fixes: SkillFixes
    bot: string
    messages: Message[]
    openMessage: (id: string) => void
    openSkill: (id: string) => void
}

/** One quiet line in the conversation for what a review proposed. Its card opens in place. */
export default function SkillFixLine({ fix, fixes, bot, messages, openMessage, openSkill }: Props) {
    const { id, line, status, canUndo } = fix
    const [answered, answer] = useState(false)
    const { busy, feedback, run } = useServiceAction()
    const open = fixes.open === id && status === 'waiting'
    const words = outcome(fix)
    function send(progress: string, action: 'answerSkillFix' | 'undoSkillFix', args?: object) {
        void run(progress, () => fixes.send(action, fix, args), () => answer(true), failure)
    }
    const card = {
        fix, fixes, bot, busy, feedback, openSkill,
        save: (values: SkillFields) => send('Saving skill…', 'answerSkillFix', { approved: true, ...values }),
        discard: { title: 'Discard', press: () => send('Discarding…', 'answerSkillFix', { approved: false }) },
        cited: <CitedMessages {...{ ids: fix.messageIds, messages, openMessage }} />,
    }
    return (
        <View style={[s.group, { paddingVertical: layout.small }]}>
            <View style={[s.row, { flexWrap: 'wrap' }]}>
                <View style={{ flexGrow: 1, flexShrink: 1, flexBasis: layout.tabletRail }}>
                    <T kind="sub" select>{line}</T>
                </View>
                {words ? <Outcome words={words} focus={answered} /> :
                    <Button title={(open ? 'Hide: ' : 'Review: ') + line} label={open ? 'Hide' : 'Review'} expanded={open}
                        press={() => fixes.show(open ? undefined : id)} />}
                {canUndo && <Button title={'Undo: ' + line} label="Undo" disabled={busy}
                    press={() => send('Undoing…', 'undoSkillFix')} />}
            </View>
            {open ? fix.values ? <Proposed {...card} values={fix.values} /> : <Problem {...card} /> : feedback}
        </View>
    )
}

type CardProps = Pick<Props, 'fix' | 'fixes' | 'bot' | 'openSkill'> & {
    busy: boolean
    feedback: React.ReactNode
    save: (values: SkillFields) => void
    discard: { title: string; press: () => void }
    cited: React.ReactNode
}

function Proposed({ fix, fixes, bot, busy, feedback, save, discard, cited, values }: CardProps & { values: SkillFields }) {
    const [edited, edit] = useState(fixes.drafts.get(fix.id) ?? values)
    return (
        <SkillCard {...{ busy, feedback }} kind={fix.kind === 'new' ? 'new' : 'change'} values={edited} before={fix.before}
            label={`${bot} proposes a skill: ${values.name}`} save={() => save(edited)} decline={discard}
            edit={fix.canDecide ? next => { fixes.drafts.set(fix.id, next); edit(next) } : undefined}>
            {cited}
        </SkillCard>
    )
}

/** The conversation still works without them, so this stays quiet. */
export function FixesUnread({ retry }: { retry: () => void }) {
    return (
        <View style={[s.row, { flexWrap: 'wrap' }]} accessibilityLiveRegion="polite">
            <T kind="sub">Couldn’t check for skill fixes.</T>
            <Button title="Check for skill fixes again" label="Try again" press={retry} />
        </View>
    )
}

/** After text from outside, a review writes no steps. It only says where to look. */
function Problem({ fix, openSkill, busy, feedback, discard, cited }: CardProps) {
    const c = useTheme()
    const { skillId } = fix
    return (
        <View style={[s.panel, { backgroundColor: c.panel }]}>
            <T>This conversation read text from outside, so the bot wrote no fix. Check the skill yourself.</T>
            {cited}
            {skillId && <SkillLink title="Open in Skills" press={() => openSkill(skillId)} />}
            {feedback}
            {fix.canDecide ? <Button {...discard} disabled={busy} style={{ alignSelf: 'flex-start' }} />
                : <T>{cannotSave}</T>}
        </View>
    )
}

function CitedMessages({ ids, messages, openMessage }: Pick<Props, 'messages' | 'openMessage'> & { ids: string[] }) {
    const c = useTheme()
    if (!ids.length) return null
    return (
        <View>
            <T kind="sub">Based on</T>
            {ids.map(id => {
                const words = messagePreview(messages.find(message => message.id === id)) || 'A message not on this page'
                return (
                    <Button key={id} title={'Go to message: ' + words} press={() => openMessage(id)}
                        style={[s.row, { paddingHorizontal: 0 }]}>
                        <Icon name="Reply" color={c.sub} size={cardLayout.mark} />
                        <View style={s.fill}><T one color={c.intent}>{words}</T></View>
                    </Button>
                )
            })}
        </View>
    )
}
