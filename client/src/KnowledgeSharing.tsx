import React, { useState } from 'react'
import { View } from 'react-native'
import { Field } from './AutomationControls'
import { failure, type Bot, type Request } from './client'
import { CrewDialog } from './CrewActions'
import { counted, pageLimits, removedBotPages, type BaseBot, type BaseChoice, type KnowledgeBase } from './knowledge'
import { Select } from './KnowledgePieces'
import { useServiceAction } from './ServiceScreen'
import { knowledgeLayout, layout } from './theme'
import { Button, Problem, T, s } from './ui'

const access = [
    { id: 'none', name: 'No access' }, { id: 'read', name: 'Can read' }, { id: 'write', name: 'Can read and write' },
]

/** Which bots may use a base, and the name of a shared one. */
export function ShareKnowledge({ request, base, name: first, bots, close, saved }: {
    request: Request
    /** Left out for a new shared base. */
    base?: KnowledgeBase
    name: string
    bots: Bot[]
    close: () => void
    saved: (base: KnowledgeBase) => void
}) {
    const [name, rename] = useState(base ? base.name ?? '' : '')
    const [chosen, choose] = useState<BaseBot[]>(base?.bots ?? [])
    const [problem, report] = useState('')
    const { busy, run } = useServiceAction()
    const owned = !!base?.botId
    function save() {
        report('')
        void run('Saving', () => request<KnowledgeBase>(base ? 'changeKnowledgeBase' : 'createKnowledgeBase', {
            ...(base && { base: base.id }), name: name.trim(), bots: chosen,
        }), saved, reason => {
            report(failure(reason))
            return ''
        })
    }
    return (
        <CrewDialog title={owned ? first === removedBotPages ? 'Bots that use these pages' : `Bots that use ${first}’s pages` : base ? 'Bots and name' : 'New shared knowledge base'}
            close={close} locked={busy} cancelTitle="Cancel" footer={<>
                {!!problem && <Problem text={problem} />}
                <Button primary title={busy ? 'Saving' : base ? 'Save changes' : 'Create knowledge base'}
                    disabled={busy || (!owned && !name.trim())} press={save} />
            </>}>
            {!owned && <Field label="Name" value={name} onChangeText={rename} editable={!busy} maxLength={pageLimits.name} />}
            <View style={s.group}>
                <T kind="name">Bots</T>
                {bots.map(bot => {
                    const own = bot.id === base?.botId
                    const now = chosen.find(row => row.botId === bot.id)
                    return (
                        <View key={bot.id} style={[s.row, { flexWrap: 'wrap', rowGap: layout.small }]}>
                            <View style={{ flexGrow: 1, flexShrink: 1, flexBasis: layout.tabletRail / 2 }}><T lines={2}>{bot.name}</T></View>
                            <View style={{ flexGrow: 1, flexBasis: knowledgeLayout.label }}>
                                <Select title={'Access of ' + bot.name} disabled={own || busy} choices={access}
                                    value={own ? 'write' : now ? now.canWrite ? 'write' : 'read' : 'none'}
                                    choose={id => choose([...chosen.filter(row => row.botId !== bot.id),
                                        ...id === 'none' ? [] : [{ botId: bot.id, canWrite: id === 'write' }]])} />
                            </View>
                        </View>
                    )
                })}
            </View>
            <T kind="sub">Everyone in this space can read and change the pages.</T>
        </CrewDialog>
    )
}

export function RemoveKnowledge({ request, choice, close, removed }: {
    request: Request
    choice: BaseChoice & { base: KnowledgeBase }
    close: () => void
    removed: () => void
}) {
    const [problem, report] = useState('')
    const { busy, run } = useServiceAction()
    return (
        <CrewDialog title={`Remove ${choice.name}?`} close={close} locked={busy} cancelTitle="Keep it" footer={<>
            {!!problem && <Problem text={problem} />}
            <Button primary destructive mark="Trash" title={busy ? 'Removing' : 'Remove'} disabled={busy} press={() => {
                report('')
                void run('Removing', () => request('removeKnowledgeBase', { base: choice.base.id }), removed, reason => {
                    report(failure(reason))
                    return ''
                })
            }} />
        </>}>
            <T>
                {counted(choice.base.pages, 'page')} and {choice.base.pages === 1 ? 'its' : 'their'} history are removed. This cannot be undone.
                {' '}Save a copy first to keep {choice.base.pages === 1 ? 'it' : 'them'}.
            </T>
        </CrewDialog>
    )
}
