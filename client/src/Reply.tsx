import React from 'react'
import {
    SafeAreaView,
    Text,
    View,
    StyleSheet,
    Platform,
    ScrollView,
    useWindowDimensions,
} from 'react-native'
import { useTheme, type TypeFace } from './theme'
import { readingHeading } from './appearanceSettings'
import Copy from './Copy'
import { Modal } from './Modal'
import { drawnBlocks, streamingReplyBlocks, type StreamBlockCache } from './replyBlocks'
import { blockPart, textPart } from './findText'
import { Marked, useCurrentMatch, useMatchPlace } from './findMarks'
import { bringMark } from './findPlatform'
import { PageLinks, linkProps } from './pageLinks'
import { s, T, Button, Icon } from './ui'
import type { Bot } from './client'
import { linux } from './hostPlatform'
import { Pressable } from './Pressable'
import { mentionedBot, type ReferenceMark } from './composerReferences'

export type Span = {
    text: string
    style: { strong: boolean; emphasis: boolean; struck: boolean; machine: boolean }
    /** The knowledge page these words link to. */
    page?: string
}
export type ReplyBlock = {
    kind: string
    spans: Span[]
    depth: number
    marker?: string
    quoted: boolean
    language?: string
    code?: { label: string; preview?: string; open: string }
    rows?: Span[][][]
}

const styles = StyleSheet.create({
    heading: { fontWeight: '700', fontSize: 19, lineHeight: 26, letterSpacing: -0.3 },
    code: { fontFamily: Platform.select({ ios: 'Menlo', windows: 'Consolas', default: 'monospace' }), fontSize: 14, lineHeight: 21 },
    snippet: { padding: 13, borderRadius: 12, gap: 5 },
    number: { minWidth: 19, textAlign: 'right', fontWeight: '600' },
    group: { gap: 10 },
})
// The resolver supplies a browser font stack. Native hosts use the platform fallback
// until those families are bundled. Code retains the platform monospace face.
function face(value?: TypeFace) {
    if (!value || Platform.OS === 'web') return value
    const { fontFamily, ...metrics } = value
    return metrics
}

const lengthOf = (spans: Span[]) => spans.reduce((sum, { text }) => sum + text.length, 0)

function Inline({ spans, part }: { spans: Span[]; part: string }) {
    const c = useTheme()
    const follow = React.useContext(PageLinks)
    let offset = 0
    return (
        <>
            {spans.map(({ text, style, page }, i) => {
                const at = offset
                offset += text.length
                const link = page ? follow?.(page) : undefined
                return <Text
                    key={i}
                    {...(link && linkProps(link, text))}
                    style={[
                        link && { textDecorationLine: 'underline' },
                        link?.missing && { textDecorationStyle: 'dotted', color: c.sub },
                        style.strong && { fontWeight: '700' },
                        style.emphasis && { fontStyle: 'italic' },
                        style.struck && { textDecorationLine: 'line-through' },
                        style.machine && [styles.code, face(c.type?.mono)],
                        style.machine && { backgroundColor: c.over },
                    ]}
                >
                    <Marked part={part} text={text} offset={at} />
                </Text>
            })}
        </>
    )
}

function Cell({ part, spans, name, head }: { part: string; spans: Span[]; name: string; head: boolean }) {
    const c = useTheme()
    const value = spans.map((span) => span.text).join('')
    return (
        <Text
            ref={useMatchPlace(part, value.length)}
            selectable
            accessibilityRole={head ? 'header' : 'text'}
            accessibilityLabel={!head && name ? name + ', ' + value : undefined}
            style={[head ? s.name : s.body,
                face(head && c.type ? readingHeading(c.type.name, c.type.reading) : c.type?.reading), { color: c.ink }]}
        >
            <Inline spans={spans} part={part} />
        </Text>
    )
}

function Grid({ rows, block }: { rows: Span[][][]; block: number }) {
    const c = useTheme(),
        { fontScale } = useWindowDimensions()
    const [width, measure] = React.useState(0)
    const columns = rows[0].length
    const size = Math.max(Math.floor(width / columns), Math.ceil(104 * fontScale))
    const overflow = size * columns > width
    const scroll = React.useRef<React.ComponentRef<typeof ScrollView>>(null)
    const match = useCurrentMatch()
    const column = match?.part.startsWith(blockPart(block) + '/') ? Number(match.part.split('/')[2]) : undefined
    React.useEffect(() => {
        if (column !== undefined && overflow)
            scroll.current?.scrollTo({ x: size * column - (width - size) / 2, animated: false })
    }, [match?.landing, column, overflow, size, width])
    return (
        <View
            testID="reply-table"
            style={{ borderRadius: 12, overflow: 'hidden', backgroundColor: c.panel }}
            onLayout={(event) => measure(event.nativeEvent.layout.width)}
        >
            <ScrollView
                ref={scroll}
                horizontal
                directionalLockEnabled
                nestedScrollEnabled
                scrollEnabled={overflow}
                {...(Platform.OS === 'web' && overflow ? { tabIndex: 0 as const } : {})}
                accessibilityLabel="Reply table"
                showsHorizontalScrollIndicator={overflow}
            >
                <View>
                    {rows.map((row, r) => (
                        <View
                            key={r}
                            style={{
                                flexDirection: 'row',
                                backgroundColor: r === 0 ? c.over : c.panel,
                                borderTopWidth: r ? StyleSheet.hairlineWidth : 0,
                                borderColor: c.line,
                            }}
                        >
                            {row.map((cell, col) => (
                                <View
                                    key={col}
                                    style={{
                                        width: size,
                                        paddingHorizontal: 9,
                                        paddingVertical: 10,
                                    }}
                                >
                                    <Cell part={blockPart(block, r, col)} spans={cell} head={r === 0}
                                        name={rows[0][col].map((span) => span.text).join('')} />
                                </View>
                            ))}
                        </View>
                    ))}
                </View>
            </ScrollView>
        </View>
    )
}

function Code({ block, copy, part }: { block: ReplyBlock; copy: boolean; part: string }) {
    const c = useTheme()
    const [open, show] = React.useState(false)
    const [wrap, setWrap] = React.useState(true)
    const label = block.code?.label || block.language || 'Code'
    const caption = block.code?.open || 'Open full screen'
    const source = block.spans.map((v) => v.text).join('')
    const close = () => show(false)
    const drawn = block.code?.preview ?? source
    const text = (
        <Text ref={bringMark} selectable testID="code-source" style={[styles.code, face(c.type?.mono), { color: c.ink }]}>
            <Marked part={part} text={source} />
        </Text>
    )
    return (
        <>
            <View style={[s.row, { gap: 3, flexWrap: 'wrap' }]}>
                <View style={[s.fill, { minWidth: 48 }]}>
                    <T kind="sub" one>
                        {label}
                    </T>
                </View>
                {copy && <Copy code text={source} />}
                <Button title={caption} press={() => show(true)}>
                    {block.code?.preview ? (
                        <T color={c.live}>{caption}</T>
                    ) : (
                        <Icon name="Expand" size={20} color={c.sub} />
                    )}
                </Button>
            </View>
            <Text ref={useMatchPlace(part, drawn.length)} selectable style={[styles.code, face(c.type?.mono), { color: c.ink }]}>
                <Marked part={part} text={drawn} />
            </Text>
            {open && (
                <Modal presentationStyle="fullScreen" onRequestClose={close} supportedOrientations={['portrait', 'landscape']}>
                    <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                        <View style={[s.bar, { borderColor: c.line }]}>
                            <Button title="Close full screen" icon="‹" press={close} />
                            <View style={s.fill}>
                                <T kind="name" one>
                                    {label}
                                </T>
                            </View>
                            <Button title="Wrap lines" active={wrap} press={() => setWrap(!wrap)} />
                        </View>
                        <ScrollView
                            style={s.fill}
                            contentContainerStyle={s.inset}
                            keyboardShouldPersistTaps="handled"
                        >
                            {wrap ? (
                                text
                            ) : (
                                <ScrollView
                                    horizontal
                                    testID="code-horizontal"
                                    showsHorizontalScrollIndicator
                                >
                                    {text}
                                </ScrollView>
                            )}
                        </ScrollView>
                        {copy && (
                            <View
                                style={{
                                    paddingHorizontal: 14,
                                    borderTopWidth: 1,
                                    borderColor: c.line,
                                    alignItems: 'flex-end',
                                }}
                            >
                                <Copy code text={source} />
                            </View>
                        )}
                    </SafeAreaView>
                </Modal>
            )}
        </>
    )
}

function Block({ block, copy, index }: { block: ReplyBlock; copy: boolean; index: number }) {
    const c = useTheme()
    const part = blockPart(index)
    const place = useMatchPlace(part, lengthOf(block.spans))
    const heading = /^h[1-6]$/.test(block.kind)
    const code = block.kind === 'pre'
    if (block.rows?.length) return <Grid rows={block.rows} block={index} />
    if (block.kind === 'hr')
        return <View style={{ height: StyleSheet.hairlineWidth, backgroundColor: c.line }} />
    return (
        <View
            style={{
                flexDirection: 'row',
                alignItems: 'flex-start',
                gap: 8,
                marginLeft: Math.max(0, block.depth - 1) * 15,
            }}
        >
            {block.marker && (
                <Text style={[s.body, face(c.type?.reading), styles.number, { color: c.sub }]}>{block.marker}</Text>
            )}
            <View
                style={[
                    s.fill,
                    block.quoted && { borderLeftWidth: 3, borderColor: c.line, paddingLeft: 12 },
                    code && [styles.snippet, { backgroundColor: c.panel }],
                ]}
            >
                {code ? (
                    <Code block={block} copy={copy} part={part} />
                ) : (
                    <Text
                        ref={place}
                        selectable
                        accessibilityRole={heading ? 'header' : undefined}
                        // The screen around the text has the first level.
                        {...(heading ? { 'aria-level': Math.min(6, Number(block.kind[1]) + 1) } : {})}
                        style={[
                            s.body,
                            heading && styles.heading,
                            face(heading && c.type ? readingHeading(c.type.heading, c.type.reading) : c.type?.reading),
                            { color: block.quoted ? c.sub : c.ink },
                        ]}
                    >
                        <Inline spans={block.spans} part={part} />
                    </Text>
                )}
            </View>
        </View>
    )
}
// The names a person chose with @, kept as plain text when the bot has gone.
type Words = { offset: number; text: string }
type Named = Words | (Words & { label: string; visit: () => void })

function named(text: string, skills: ReferenceMark[], open: (id: string) => void, bots?: Bot[], openBot?: (bot: Bot) => void): Named[] {
    let from = 0
    const links = skills.flatMap<Named>(skill => {
        const bot = bots && mentionedBot(skill, bots)
        if (skill.kind === 'bot' && (!bot || !openBot)) return []
        const visit = () => bot ? openBot?.(bot) : open(skill.id)
        const label = bot ? 'Open chat with ' + bot.name : 'Open the skill ' + skill.name
        const before = { offset: from, text: text.slice(from, skill.start) }
        from = skill.start + skill.name.length + 1
        return [before, { offset: skill.start, text: text.slice(skill.start, from), visit, label }]
    })
    return [...links, { offset: from, text: text.slice(from) }].filter(part => part.text)
}

export default React.memo(function Reply({
    text,
    blocks: supplied,
    copy = false,
    format = true,
    streaming = false,
    skills,
    bots,
    openBot,
    openSkill,
}: {
    skills?: ReferenceMark[]
    bots?: Bot[]
    openBot?: (bot: Bot) => void
    openSkill?: (id: string) => void
    format?: boolean
    streaming?: boolean
    text: string
    blocks?: ReplyBlock[]
    copy?: boolean
}) {
    const [source, show] = React.useState(false)
    const c = useTheme()
    const match = useCurrentMatch()
    const streamCache = React.useRef<StreamBlockCache>({ prefix: '', prefixBlocks: [] })
    const place = useMatchPlace(textPart, text.length)
    const body = [s.body, face(c.type?.reading), { color: c.ink }]
    const parts = skills?.length && openSkill ? named(text, skills, openSkill, bots, openBot) : []
    // Desktop native hosts give only the paragraph a keyboard target. Give each link its own.
    const separate = (linux || Platform.OS === 'windows') && parts.some(part => 'visit' in part)
    const words = parts.map(part => {
        const marked = <Marked key={part.offset} part={textPart} text={part.text} offset={part.offset} />
        if (!('visit' in part)) return separate
            ? <Text key={part.offset} selectable style={body}>{marked}</Text> : marked
        const { visit, label } = part
        const underline = { textDecorationLine: 'underline' as const }
        if (separate) return (
            <Pressable key={part.offset} accessibilityRole="link" accessibilityLabel={label} onPress={visit}
                style={{ flexShrink: 1 }}>
                <Text style={[body, underline]}>{marked}</Text>
            </Pressable>
        )
        return (
            <Text key={part.offset} role="link" accessibilityLabel={label} style={underline} onPress={visit}
                {...(Platform.OS === 'web' ? {
                    tabIndex: 0 as const,
                    onKeyDown: (event: { nativeEvent: { key: string } }) => {
                        if (event.nativeEvent.key === 'Enter') visit()
                    },
                } : {})}>{marked}</Text>
        )
    })
    const plain = separate ? (
        <View ref={place} style={{ flexDirection: 'row', flexWrap: 'wrap' }}>{words}</View>
    ) : (
        <Text ref={place} selectable style={body}>{words.length ? words : <Marked part={textPart} text={text} />}</Text>
    )
    const blocks = React.useMemo(
        () =>
            streaming && !supplied?.length && format
                ? streamingReplyBlocks(text, streamCache.current)
                : drawnBlocks(text, supplied, format),
        [supplied, format, streaming, text],
    )
    if (!blocks.length) return plain
    const table = blocks.some((b) => b.rows?.length)
    // Find marks the formatted reply, so a match in a table shows it.
    const raw = table && source && !match
    return (
        <View style={styles.group}>
            {raw ? (
                plain
            ) : (
                blocks.map((block, i) => <Block copy={copy} key={i} index={i} block={block} />)
            )}
            {table && (
                <Button
                    title={raw ? 'Show formatted reply' : 'Show Markdown'}
                    style={{ alignSelf: 'flex-start' }}
                    press={() => show(!raw)}
                />
            )}
        </View>
    )
})
