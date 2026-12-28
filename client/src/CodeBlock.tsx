import React, { useContext, useMemo } from 'react'
import { Platform, StyleSheet, Text, View } from 'react-native'
import Copy from './Copy'
import { Found, Marked } from './findMarks'
import { highlight, languageName, type TokenKind } from './syntax'
import { layout, useTheme, type Colors, type TypeFace } from './theme'
import { s, T } from './ui'

export const codeStyles = StyleSheet.create({
    text: { fontFamily: Platform.select({ ios: 'Menlo', windows: 'Consolas', default: 'monospace' }), fontSize: 14, lineHeight: 21 },
    frame: { padding: 13, borderRadius: 12, gap: 5 },
})

// The resolver supplies a browser font stack. Native hosts use the platform fallback
// until those families are bundled. Code retains the platform monospace face.
export function face(value?: TypeFace) {
    if (!value || Platform.OS === 'web') return value
    const { fontFamily, ...metrics } = value
    return metrics
}

// Every color is one the theme already checks for reading on its panels, so code follows the theme.
function tint(c: Colors, kind: TokenKind) {
    switch (kind) {
        case 'keyword': return c.intent
        case 'string': return c.success ?? c.live
        case 'number': return c.warning ?? c.intent
        case 'property': return c.live
        case 'comment': return c.caption ?? c.sub
        default: return c.ink
    }
}

/**
 * Code in its language's colors. While find marks a place in it, the marks are drawn instead,
 * so a match never has to compete with a keyword's color.
 */
export function CodeWords({ source, language, part }: { source: string; language?: string; part?: string }) {
    const c = useTheme()
    const found = useContext(Found)
    const marked = !!part && !!found?.parts.get(part)
    const tokens = useMemo(() => highlight(source, language), [source, language])
    if (marked) return <Marked part={part} text={source} />
    return tokens.map((token, index) =>
        token.kind === 'plain' ? token.text : (
            <Text key={index} style={{ color: tint(c, token.kind), fontStyle: token.kind === 'comment' ? 'italic' : 'normal' }}>
                {token.text}
            </Text>
        ),
    )
}

/** The line above a block: its language at the start, other controls, then Copy at the end. */
export function CodeHeader({ language, label, text, copyTitle = 'Copy code', copy = true, children }: {
    language?: string
    label?: string
    text: string
    copyTitle?: string
    copy?: boolean
    children?: React.ReactNode
}) {
    return (
        <View style={[s.row, { gap: layout.tiny, flexWrap: 'wrap' }]}>
            <View style={[s.fill, { minWidth: 48 }]}>
                <T kind="sub" one>
                    {label || languageName(language) || 'Code'}
                </T>
            </View>
            {children}
            {copy && <Copy icon code label={copyTitle} text={text} />}
        </View>
    )
}

/** A whole block on the panel fill: the header, then the code, wrapped to the width. */
export function CodeBlock({ text, language, copyTitle, shown }: {
    text: string
    language?: string
    copyTitle?: string
    /** The part drawn when it is shorter than the text Copy takes. */
    shown?: string
}) {
    const c = useTheme()
    return (
        <View style={[codeStyles.frame, { backgroundColor: c.panel }]}>
            <CodeHeader language={language} text={text} copyTitle={copyTitle} />
            <Text selectable style={[codeStyles.text, face(c.type?.mono), { color: c.ink }]}>
                <CodeWords source={shown ?? text} language={language} />
            </Text>
        </View>
    )
}
