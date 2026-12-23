import React from 'react'
import {
    Modal,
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
import { strongText } from './messageReading'
import { s, T, Button, Icon } from './ui'
import type { SkillMark } from './composerReferences'

type Span = {
    text: string
    style: { strong: boolean; emphasis: boolean; struck: boolean; machine: boolean }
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
    code: { fontFamily: Platform.OS === 'ios' ? 'Menlo' : 'monospace', fontSize: 14, lineHeight: 21 },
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

function Inline({ spans }: { spans: Span[] }) {
    const c = useTheme()
    return (
        <>
            {spans.map(({ text, style }, i) => (
                <Text
                    key={i}
                    style={[
                        style.strong && { fontWeight: '700' },
                        style.emphasis && { fontStyle: 'italic' },
                        style.struck && { textDecorationLine: 'line-through' },
                        style.machine && [styles.code, face(c.type?.mono)],
                        style.machine && { backgroundColor: c.over },
                    ]}
                >
                    {text}
                </Text>
            ))}
        </>
    )
}

function Grid({ rows }: { rows: Span[][][] }) {
    const c = useTheme(),
        { fontScale } = useWindowDimensions()
    const [width, measure] = React.useState(0)
    const columns = rows[0].length
    const size = Math.max(Math.floor(width / columns), Math.ceil(104 * fontScale))
    const overflow = size * columns > width
    return (
        <View
            testID="reply-table"
            style={{ borderRadius: 12, overflow: 'hidden', backgroundColor: c.panel }}
            onLayout={(event) => measure(event.nativeEvent.layout.width)}
        >
            <ScrollView
                horizontal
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
                            {row.map((cell, col) => {
                                const name = rows[0][col].map((span) => span.text).join('')
                                const value = cell.map((span) => span.text).join('')
                                return (
                                    <View
                                        key={col}
                                        style={{
                                            width: size,
                                            paddingHorizontal: 9,
                                            paddingVertical: 10,
                                        }}
                                    >
                                        <Text
                                            selectable
                                            accessibilityRole={r === 0 ? 'header' : 'text'}
                                            accessibilityLabel={
                                                r && name ? name + ', ' + value : undefined
                                            }
                                            style={[r === 0 ? s.name : s.body,
                                                face(r === 0 && c.type ? readingHeading(c.type.name, c.type.reading) : c.type?.reading), { color: c.ink }]}
                                        >
                                            <Inline spans={cell} />
                                        </Text>
                                    </View>
                                )
                            })}
                        </View>
                    ))}
                </View>
            </ScrollView>
        </View>
    )
}

function Code({ block, copy }: { block: ReplyBlock; copy: boolean }) {
    const c = useTheme()
    const [open, show] = React.useState(false)
    const [wrap, setWrap] = React.useState(true)
    const label = block.code?.label || block.language || 'Code'
    const caption = block.code?.open || 'Open full screen'
    const source = block.spans.map((v) => v.text).join('')
    const close = () => show(false)
    const text = (
        <Text selectable testID="code-source" style={[styles.code, face(c.type?.mono), { color: c.ink }]}>
            {source}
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
            <Text selectable style={[styles.code, face(c.type?.mono), { color: c.ink }]}>
                {block.code?.preview ?? source}
            </Text>
            {open && (
                <Modal onRequestClose={close} supportedOrientations={['portrait', 'landscape']}>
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

function Block({ block, copy }: { block: ReplyBlock; copy: boolean }) {
    const c = useTheme()
    const heading = /^h[1-6]$/.test(block.kind)
    const code = block.kind === 'pre'
    if (block.rows?.length) return <Grid rows={block.rows} />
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
                    <Code block={block} copy={copy} />
                ) : (
                    <Text
                        selectable
                        accessibilityRole={heading ? 'header' : undefined}
                        style={[
                            s.body,
                            heading && styles.heading,
                            face(heading && c.type ? readingHeading(c.type.heading, c.type.reading) : c.type?.reading),
                            { color: block.quoted ? c.sub : c.ink },
                        ]}
                    >
                        <Inline spans={block.spans} />
                    </Text>
                )}
            </View>
        </View>
    )
}
// The names a person chose with @, each a link to its skill.
function named(text: string, skills: SkillMark[], open: (id: string) => void) {
    let from = 0
    const words = skills.flatMap(skill => {
        const before = text.slice(from, skill.start)
        from = skill.start + skill.name.length + 1
        return [before, (
            <Text key={skill.start} role="link" accessibilityLabel={'Open the skill ' + skill.name}
                style={{ textDecorationLine: 'underline' }} onPress={() => open(skill.id)}
                {...(Platform.OS === 'web' ? {
                    tabIndex: 0 as const,
                    onKeyDown: (event: { nativeEvent: { key: string } }) => {
                        if (event.nativeEvent.key === 'Enter') open(skill.id)
                    },
                } : {})}>
                {text.slice(skill.start, from)}
            </Text>
        )]
    })
    return [...words, text.slice(from)]
}

export default React.memo(function Reply({
    text,
    blocks,
    copy = false,
    format = true,
    skills,
    openSkill,
}: {
    skills?: SkillMark[]
    openSkill?: (id: string) => void
    format?: boolean
    text: string
    blocks?: ReplyBlock[]
    copy?: boolean
}) {
    const [source, show] = React.useState(false)
    const c = useTheme()
    const plain = <Text selectable style={[s.body, face(c.type?.reading), { color: c.ink }]}>
        {skills && openSkill ? named(text, skills, openSkill) : text}
    </Text>
    if (!blocks?.length) {
        if (!format || !text.includes('**')) return plain
        return (
            <Text selectable style={[s.body, face(c.type?.reading), { color: c.ink }]}>
                {strongText(text).map((run, index) => run.strong
                    ? <Text key={index} style={{ fontWeight: '700' }}>{run.text}</Text> : run.text)}
            </Text>
        )
    }
    const table = blocks.some((b) => b.rows?.length)
    const raw = table && source
    return (
        <View style={styles.group}>
            {raw ? (
                plain
            ) : (
                blocks.map((block, i) => <Block copy={copy} key={i} block={block} />)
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
