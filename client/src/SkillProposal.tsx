import React, { useEffect, useRef, useState } from 'react'
import { View } from 'react-native'
import { failure, type Request } from './client'
import { useOptions } from './EditorChoices'
import { Pending } from './Feedback'
import { useServiceAction } from './ServiceScreen'
import SkillCard, { Outcome, SkillLink } from './SkillCard'
import type { SkillAnswer, SkillProposal as Proposal } from './skillProposals'
import type { SkillFields } from './skills'
import { useTheme } from './theme'
import { T, s } from './ui'

type Props = {
    call: string
    bot: string
    /** Whether the call still waits, as the run tells it. */
    waiting: boolean
    request: Request
    openSkill?: (id: string) => void
    /** Keeps what a person typed while the card is off screen. */
    drafts?: Map<string, SkillFields>
    answered?: () => void
}

/** A bot asks to save a skill, or to change one it proposed, in the middle of its run. */
export default function SkillProposal({ call, bot, waiting, request, openSkill, drafts, answered }: Props) {
    const loaded = useOptions<Proposal>(request, 'skillProposal', { call })
    const [settled, settle] = useState<Proposal>()
    const [edited, edit] = useState(drafts?.get(call))
    const { busy, feedback, run } = useServiceAction()
    const asked = useRef(waiting)
    const checkElsewhere = React.useEffectEvent(() => {
        if (asked.current && !waiting && !settled && !busy) loaded.refresh()
        asked.current = waiting
    })
    useEffect(() => checkElsewhere(), [waiting])
    const proposal = settled ?? loaded.data ?? loaded.previous
    if (!proposal) return loaded.loading ? <Pending>Loading the proposed skill…</Pending> : loaded.notice
    if (proposal.state !== 'waiting') {
        const { state, skillId } = proposal
        return <Settled words={stateWords[state]} name={proposal.values.name} focus={!!settled}
            open={state === 'saved' && skillId && openSkill ? () => openSkill(skillId) : undefined} />
    }
    const values = edited ?? proposal.values
    function answer(approved: boolean) {
        void run(approved ? 'Saving skill…' : 'Declining…',
            () => sendAnswer(request, { call, approved, ...(approved && values) }), value => {
                settle(value)
                drafts?.delete(call)
                answered?.()
            }, failure)
    }
    return <SkillCard {...{ kind: proposal.kind, before: proposal.before, values, busy, feedback }}
        label={`${bot} proposes a skill: ${proposal.values.name}`}
        edit={proposal.canSave ? next => { drafts?.set(call, next); edit(next) } : undefined}
        save={() => answer(true)} decline={{ title: 'Decline', press: () => answer(false) }} />
}

// A refusal can mean that someone answered on another device. What they answered is then the news.
async function sendAnswer(request: Request, args: { call: string; approved: boolean }) {
    try {
        return await request<Proposal>('answerSkillProposal', args)
    } catch (error) {
        const now = await request<Proposal>('skillProposal', { call: args.call }).catch(() => undefined)
        if (now && now.state !== 'waiting') return now
        throw error
    }
}

const stateWords = {
    saved: 'Skill saved', declined: 'Declined', closed: 'This proposal closed before anyone answered.', waiting: '',
}

/** The same outcome, read from the conversation after its run ended. */
export function AnsweredSkill({ answer, openSkill }: { answer: SkillAnswer } & Pick<Props, 'openSkill'>) {
    const { saved, skillId, name } = answer
    return <Settled words={saved ? stateWords.saved : stateWords.declined} name={name}
        open={skillId && openSkill ? () => openSkill(skillId) : undefined} />
}

function Settled({ words, name, focus, open }: { words: string; name: string; focus?: boolean; open?: () => void }) {
    const c = useTheme()
    return (
        <View style={[s.panel, { backgroundColor: c.panel }]}>
            <Outcome {...{ words, focus }} />
            <T select>{name}</T>
            {open && <SkillLink title="Open in Skills" press={open} />}
        </View>
    )
}
