import React, { useState } from 'react'
import { View } from 'react-native'
import { prepareAnswer, type AgentCard, type CardAnswer, type Draft, type Question } from './agentCards'
import ReplyLinks from './ReplyLinks'
import { cardLayout as layout, useTheme } from './theme'
import { Button, Input, s, T } from './ui'

const words: Record<string, string> = {
    ok: 'OK', attention: 'Needs attention', unknown: 'Not known', to_do: 'To do',
    doing: 'Doing', done: 'Done', failed: 'Failed',
}
const wrap = [s.row, { flexWrap: 'wrap' as const }]
const column = { flexGrow: 1, flexBasis: layout.fieldWidth }
const start = { alignItems: 'flex-start' as const }

function customLabel(options: string[]) {
    const names = new Set(options.map(value => value.trim().toLowerCase()))
    let label = 'Something else'
    if (names.has(label.toLowerCase())) label = 'Write another answer'
    while (names.has(label.toLowerCase())) label += '…'
    return label
}

function Status({ state }: { state: string }) {
    const c = useTheme()
    const color = state === 'failed' ? c.error : state === 'attention' ? c.warning :
        state === 'doing' ? c.live : state === 'done' || state === 'ok' ? c.success : c.sub
    return <T kind="sub" color={color}>{words[state]}</T>
}

type Controls = {
    locked?: string
    disabled?: boolean
    sending?: boolean
    error?: string
    send?: (answer: CardAnswer) => void
}

export default function AgentCardView({ card, ...controls }: Controls & { card: AgentCard }) {
    const c = useTheme()
    const { content } = card
    const divider = { borderTopWidth: layout.line, borderColor: c.line, paddingTop: layout.space }
    const [width, resize] = useState(0)
    if (content.kind === 'fallback') return <T select>{card.title}</T>
    const states = content.kind === 'board' ? content.states : content.kind === 'checklist' ? content.items : []
    const grid = content.kind === 'table' && width >= content.columns.length * layout.fieldWidth
    return (
        <View style={[s.panel, { backgroundColor: c.panel }]}>
            <T kind="name" select>{card.title}</T>
            {!!card.text && <T select>{card.text}</T>}
            {content.kind === 'board' && (
                <View style={wrap}>
                    {content.figures.map((item, i) => (
                        <View key={i} style={column}>
                            <T kind="sub" select>{item.label}</T>
                            <T kind="title" select>{item.value}</T>
                            {!!item.state && <Status state={item.state} />}
                        </View>
                    ))}
                </View>
            )}
            {states.map((item, i) => (
                <View key={i} style={[wrap, divider]}>
                    <View style={column}><T select>{item.label}</T></View>
                    <Status state={item.state} />
                </View>
            ))}
            {content.kind === 'board' && content.rows.map((item, i) => (
                <View key={i} style={divider}>
                    <View style={wrap}>
                        <View style={column}><T select>{item.label}</T></View>
                        {!!item.value && <T kind="name" select>{item.value}</T>}
                    </View>
                    {!!item.link && <ReplyLinks links={[item.link]} />}
                </View>
            ))}
            {content.kind === 'table' && (
                <View style={s.group} onLayout={event => resize(event.nativeEvent.layout.width)}>
                    {grid && (
                        <View style={s.row}>
                            {content.columns.map((label, i) => (
                                <View key={i} style={s.fill}><T kind="sub">{label}</T></View>
                            ))}
                        </View>
                    )}
                    {content.rows.map((cells, index) => (
                        <View key={index} style={[divider, grid ? s.row : s.group, start]}>
                            {cells.map((cell, i) => (
                                <View key={i} style={grid ? s.fill : undefined}
                                    accessible accessibilityLabel={content.columns[i] + ', ' + (cell || 'Empty')}>
                                    {!grid && <T kind="sub">{content.columns[i]}</T>}
                                    <T select>{cell || '—'}</T>
                                </View>
                            ))}
                        </View>
                    ))}
                </View>
            )}
            {(content.kind === 'form' || content.kind === 'choices' || content.kind === 'replies') &&
                <Answer key={JSON.stringify(card)} {...controls} question={content} call={card.toolCallId} />}
        </View>
    )
}

function Answer({ question, call, send, disabled, sending, locked, error }: Controls & {
    question: Question; call: string
}) {
    const c = useTheme()
    const [draft, setDraft] = useState<Draft>({ selected: [], fields: new Map() })
    const [problem, report] = useState('')
    const update = (patch: Partial<Draft>) => {
        report('')
        setDraft({ ...draft, ...patch })
    }
    if (locked || !send) return (
        <View style={s.group}>
            <T select>{question.kind === 'form' ? question.fields.map(f => f.label).join('\n') :
                question.options.join('\n')}</T>
            <T kind="sub">{locked ?? 'Read only'}</T>
        </View>
    )
    function option(title: string, active: boolean, press: () => void, multiple = false) {
        const color = active ? c.intent : c.edge
        return (
            <Button key={title} title={'Choose ' + title} active={active} disabled={disabled} press={press}
                style={[s.row, { paddingVertical: layout.space, backgroundColor: active ? c.over : c.card }]}>
                <View style={[s.center, { width: layout.mark, height: layout.mark, borderWidth: layout.focus,
                    borderColor: color, borderRadius: multiple ? layout.radius : layout.mark }]}>
                    {active && <View style={{ width: layout.space, height: layout.space,
                        borderRadius: multiple ? 0 : layout.radius, backgroundColor: color }} />}
                </View>
                <View style={s.fill}><T>{title}</T></View>
            </Button>
        )
    }
    const issue = problem || error
    return (
        <View style={s.group}>
            {question.kind === 'form' ? (
                <>
                    <T kind="sub">Your answers will appear in this chat. Keep private details out.</T>
                    {question.fields.map(field => {
                        const { name, label, type, min, max } = field
                        const input = draft.fields.get(name)
                        const set = (value: string, other = false) =>
                            update({ fields: new Map(draft.fields).set(name, { value, other }) })
                        const bounds = [min != null && 'Minimum ' + min, max != null && 'Maximum ' + max]
                            .filter(Boolean).join(', ')
                        const hint = type === 'date' ? 'YYYY-MM-DD' : bounds
                        return (
                            <View key={name} style={s.group}>
                                <T kind="name">{label}{field.required ? ' (required)' : ''}</T>
                                {!!hint && <T kind="sub">{hint}</T>}
                                {field.options?.map(value => option(value,
                                    !input?.other && input?.value === value, () => set(!input?.other && input?.value === value ? '' : value)))}
                                {field.options && option(customLabel(field.options), !!input?.other, () => set('', !input?.other))}
                                {(!field.options || input?.other) && (
                                    <Input label={input?.other ? 'Another answer for ' + label : label}
                                        placeholder="" value={input?.value ?? ''} editable={!disabled}
                                        autoComplete="off" inputMode={type === 'number' ? 'decimal' : 'text'}
                                        onChangeText={value => set(value, input?.other)} />
                                )}
                            </View>
                        )
                    })}
                </>
            ) : (
                <>
                    <T kind="sub">{question.multiple ? 'Choose one or more' : 'Choose one'}</T>
                    {question.options.map((value, index) => {
                        const selected = draft.selected.includes(index)
                        return option(value, selected, () => {
                            if (!question.multiple) update({ selected: [index], other: undefined })
                            else update({ selected: selected ? draft.selected.filter(i => i !== index) : [...draft.selected, index] })
                        }, question.multiple)
                    })}
                    {question.kind === 'choices' && option(customLabel(question.options), draft.other != null,
                        () => update({ other: draft.other == null ? '' : undefined,
                            selected: question.multiple ? draft.selected : [] }), question.multiple)}
                    {draft.other != null && <Input label="Your answer" multiline value={draft.other} editable={!disabled}
                        onChangeText={other => update({ other })} />}
                </>
            )}
            {!!issue && <View accessibilityRole="alert"><T color={c.error}>{issue}</T></View>}
            <Button title={sending ? 'Sending answer…' : 'Send answer'} disabled={disabled}
                style={{ alignSelf: 'flex-start', backgroundColor: c.over }} press={() => {
                    const answer = prepareAnswer(call, question, draft)
                    if (typeof answer === 'string') report(answer)
                    else send(answer)
                }}>
                <T kind="name" color={c.intent}>{sending ? 'Sending answer…' : 'Send answer'}</T>
            </Button>
        </View>
    )
}
