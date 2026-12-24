import React, { useEffect, useState } from 'react'
import { View } from 'react-native'
import { failure, type Request } from './client'
import { FoundWords, useCurrentMatch } from './findMarks'
import { lookupPart } from './findText'
import { lookupTitle, type Lookup, type PagePlace, type Passage } from './lookups'
import { useServiceAction } from './ServiceScreen'
import { layout, useTheme } from './theme'
import { Button, Icon, T, s } from './ui'

export type LookupLinks = {
    request: Request
    openPage: (place: PagePlace) => void
    openMessage: (place: NonNullable<Passage['message']>) => void
}

const line = [s.row, { justifyContent: 'flex-start' as const, paddingHorizontal: 0, alignSelf: 'flex-start' as const }]

/** What the bot looked up or filed, as one line that opens to what was found. */
export default function LookupCard({ item, ...links }: LookupLinks & { item: Lookup; index?: number }) {
    return item.kind === 'page' ? <FiledPage item={item} {...links} /> : <Found item={item} {...links} />
}

function Found({ item, index, openPage, openMessage }: LookupLinks & { item: Exclude<Lookup, { kind: 'page' }>; index?: number }) {
    const c = useTheme()
    const [open, show] = useState(false)
    const title = lookupTitle(item)
    const part = (page?: number) => index === undefined ? undefined : lookupPart(index, page)
    const match = useCurrentMatch()
    const showMatch = React.useEffectEvent(() => {
        if (match?.part.startsWith(part() + '/')) show(true)
    })
    useEffect(() => showMatch(), [match?.landing])
    const empty = item.kind === 'pages' && !item.pages.length
    if (empty) return <FoundWords kind="sub" lines={2} part={part()} text={title} />
    return (
        <View>
            <Button title={title} expanded={open} press={() => show(!open)} style={line}>
                <Icon name={item.kind === 'pages' ? 'File' : 'Search'} size={layout.smallIcon} color={c.sub} />
                <View style={{ flexShrink: 1 }}><FoundWords kind="sub" lines={2} part={part()} text={title} /></View>
                <View style={{ transform: [{ rotate: open ? '90deg' : '0deg' }] }}>
                    <Icon name="Next" size={layout.smallIcon} color={c.sub} />
                </View>
            </Button>
            {open && <View style={{ paddingLeft: layout.section, gap: item.kind === 'pages' ? 0 : layout.gap }}>
                {item.kind === 'pages' ? item.pages.map((page, at) =>
                    <TextLink key={page.page} title={page.title} part={part(at)} press={() => openPage(page)} />)
                    : item.problem ? <T>{item.problem}</T>
                    : !item.passages.length ? <T kind="sub">Nothing found.</T>
                    : item.passages.map(({ text, at, message }, index) => (
                        <View key={index} style={index ? { borderTopWidth: layout.line, borderColor: c.line, paddingTop: layout.gap } : undefined}>
                            <T lines={3} select>{text}</T>
                            <T kind="sub">{(message ? '' : 'Note, ') + day(at)}</T>
                            {message && <TextLink title="Open in conversation"
                                name={'Open in conversation: ' + text} press={() => openMessage(message)} />}
                        </View>
                    ))}
            </View>}
        </View>
    )
}

function FiledPage({ item, index, request, openPage }: LookupLinks & { item: Extract<Lookup, { kind: 'page' }>; index?: number }) {
    const [undone, undo] = useState(false)
    const { busy, feedback, run } = useServiceAction()
    return (
        <View>
            <View style={[s.row, { flexWrap: 'wrap' }]}>
                <TextLink title={lookupTitle(item)} part={index === undefined ? undefined : lookupPart(index)} press={() => openPage(item.page)} />
                {item.change && (undone ? <View accessibilityLiveRegion="polite"><T kind="sub">Undone</T></View>
                    : <Button title={'Undo: ' + lookupTitle(item)} label="Undo" disabled={busy}
                        press={() => run('Undoing the change.', () => request('undoKnowledgeChange',
                            { base: item.page.base, change: item.change! }), () => undo(true), failure)} />)}
            </View>
            {feedback}
        </View>
    )
}

export function TextLink({ title, name = title, lines = 2, part, press }: {
    title: string
    /** Where find marks the title. */
    part?: string
    name?: string
    lines?: number
    press: () => void
}) {
    const c = useTheme()
    return (
        <Button title={name} press={press} style={line}>
            <FoundWords kind="name" color={c.intent} lines={lines} part={part} text={title} />
        </Button>
    )
}

function day(at: string) {
    const when = new Date(at)
    return Number.isFinite(when.getTime())
        ? when.toLocaleDateString(undefined, { year: 'numeric', month: 'long', day: 'numeric' }) : ''
}
