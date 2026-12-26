import React, { useState } from 'react'
import { View } from 'react-native'
import { failure } from './client'
import {
    dreamKinds, dreamOutcome, editedSince, kindTitles, placeOf, untouched, type Dream, type DreamChange, type DreamEntry,
    type DreamSource,
} from './dreams'
import { useServiceAction } from './ServiceScreen'
import { Outcome } from './SkillCard'
import { layout, useTheme } from './theme'
import { Button, T, s } from './ui'
import type { Dreams } from './useDreams'

type Props = {
    dream: Dream
    dreams: Dreams
    bot: string
    openMessage: (source: DreamSource) => void
}

/** One quiet line in the conversation for what the bot tidied overnight. Its card opens in place. */
export default function DreamLine({ dream, dreams, bot, openMessage }: Props) {
    const { id, line, status, canUndo } = dream
    const [answered, answer] = useState(false)
    const { busy, feedback, run } = useServiceAction()
    const waits = status === 'waiting'
    const opens = waits || status === 'applied'
    const open = opens && dreams.open === id
    const words = dreamOutcome(dream)
    const edited = editedSince(dream)
    const view = open ? 'Hide' : waits ? 'Review' : 'Show changes'
    function send(progress: string, action: 'answerDream' | 'undoDream', args?: object) {
        void run(progress, () => dreams.send(action, dream, args), () => {
            dreams.show(undefined)
            answer(true)
        }, failure)
    }
    return (
        <View style={[s.group, { paddingVertical: layout.small }]}>
            <View style={[s.row, { flexWrap: 'wrap' }]}>
                <View style={{ flexGrow: 1, flexShrink: 1, flexBasis: layout.tabletRail }}>
                    <T kind="sub" select>{line}</T>
                    {!!edited && <T kind="sub">{edited}</T>}
                </View>
                {!!words && <Outcome words={words} focus={answered} />}
                {opens && <Button title={`${view}: ${line}`} label={view} expanded={open}
                    press={() => dreams.show(open ? undefined : id)} />}
                {canUndo && <Button title={'Undo: ' + line} label="Undo" disabled={busy}
                    press={() => send('Undoing…', 'undoDream')} />}
            </View>
            {open && <Changes {...{ dream, bot, openMessage }}>
                {feedback}
                {waits && <View style={[s.row, { flexWrap: 'wrap' }]}>
                    <Button title="Discard" disabled={busy}
                        press={() => send('Discarding…', 'answerDream', { approved: false })} />
                    <Button title="Apply" primary disabled={busy}
                        press={() => send('Applying…', 'answerDream', { approved: true })} />
                </View>}
            </Changes>}
            {!open && feedback}
        </View>
    )
}

/** The conversation still works without them, so this stays quiet. */
export function DreamsUnread({ retry }: { retry: () => void }) {
    return (
        <View style={[s.row, { flexWrap: 'wrap' }]} accessibilityLiveRegion="polite">
            <T kind="sub">Couldn’t check for overnight changes.</T>
            <Button title="Check for overnight changes again" label="Try again" press={retry} />
        </View>
    )
}

function Changes({ dream, bot, openMessage, children }: Omit<Props, 'dreams'> & { children: React.ReactNode }) {
    const c = useTheme()
    const { changes, status, tainted, undoUntil } = dream
    const rest = untouched(dream)
    return (
        <View role="group" accessibilityLabel={`What ${bot} tidied overnight`} style={[s.panel, { backgroundColor: c.panel }]}>
            {status === 'waiting' && <>
                <T kind="name">Apply these changes?</T>
                <T kind="sub">Only the changes shown here need your approval.</T>
            </>}
            {tainted && <T>Some of what {bot} read came from outside, so check these changes closely.</T>}
            {dreamKinds.map(kind => {
                const rows = changes.filter(change => change.kind === kind)
                return !!rows.length && (
                    <View key={kind} role="group" accessibilityLabel={kindTitles[kind]} style={s.group}>
                        <T kind="name">{kindTitles[kind]}</T>
                        {rows.map((change, index) => <Row key={index} {...{ change, openMessage }} />)}
                    </View>
                )
            })}
            {!!rest && <T kind="sub">{rest}</T>}
            {undoUntil && <T kind="sub">You can undo this until {new Date(undoUntil).toLocaleString()}.</T>}
            {children}
        </View>
    )
}

function Row({ change, openMessage }: { change: DreamChange } & Pick<Props, 'openMessage'>) {
    const c = useTheme()
    const { before, after, source } = change
    const both = !!before.length && !!after
    return (
        <View style={{ gap: layout.tiny, paddingTop: layout.small, borderTopWidth: layout.line, borderColor: c.line }}>
            <T kind="sub">{placeOf(change)}</T>
            {before.map((entry, index) => <Entry key={index} entry={entry} label={both ? 'Before' : undefined} />)}
            {after && <Entry entry={after} label={both ? 'After' : undefined} />}
            {source && (
                <Button title={'Go to message: ' + (after?.text ?? before[0]?.text ?? '')} press={() => openMessage(source)}
                    style={{ alignSelf: 'flex-start', paddingHorizontal: 0 }}>
                    <T kind="name" color={c.intent}>Go to message</T>
                </Button>
            )}
        </View>
    )
}

function Entry({ entry, label }: { entry: DreamEntry; label?: string }) {
    return (
        <View>
            <T select>{label && <T kind="sub">{label + ': '}</T>}{entry.text}</T>
            {entry.due && <T kind="sub">Due {new Date(entry.due).toLocaleString()}</T>}
        </View>
    )
}
