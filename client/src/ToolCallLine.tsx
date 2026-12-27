import React, { useMemo, useState } from 'react'
import { View } from 'react-native'
import { CodeBlock } from './CodeBlock'
import { FoundWords } from './findMarks'
import { Badge } from './KnowledgePieces'
import { layout, useTheme } from './theme'
import { detailLimit, readable, type ToolCall } from './toolCalls'
import { Button, Icon, s, T } from './ui'

function Detail({ title, text, copyTitle, empty }: { title: string; text?: string; copyTitle: string; empty: string }) {
    const shown = useMemo(() => (text === undefined ? undefined : readable(text)), [text])
    const long = !!shown && shown.text.length > detailLimit
    return (
        <View style={{ gap: layout.small }}>
            <T kind="sub">{title}</T>
            {shown ? (
                <>
                    <CodeBlock
                        text={shown.text}
                        language={shown.language}
                        copyTitle={copyTitle}
                        shown={long ? shown.text.slice(0, detailLimit) : undefined}
                    />
                    {long && (
                        <T kind="sub">
                            {`Showing the first ${detailLimit.toLocaleString()} of ${shown.text.length.toLocaleString()} characters. Copy takes all of them.`}
                        </T>
                    )}
                </>
            ) : (
                <T kind="sub">{empty}</T>
            )}
        </View>
    )
}

/** A tool call's line that opens to what the bot sent and what came back. */
export function ToolCallLine({ call, part }: { call: ToolCall; part: string }) {
    const c = useTheme()
    const [open, setOpen] = useState(false)
    return (
        <View style={{ gap: layout.gap }}>
            <Button
                title={(open ? 'Hide details of ' : 'Show details of ') + call.label}
                expanded={open}
                press={() => setOpen(!open)}
                style={[s.row, { alignSelf: 'flex-start', justifyContent: 'flex-start', paddingHorizontal: 0, gap: layout.small }]}
            >
                <View style={{ transform: [{ rotate: open ? '90deg' : '0deg' }] }}>
                    <Icon name="Next" size={layout.smallIcon} color={c.sub} />
                </View>
                <View style={{ flexShrink: 1 }}>
                    <FoundWords kind={call.label.includes(' ') ? 'sub' : 'mono'} one part={part} text={call.label} />
                </View>
                {call.failed && (
                    <View style={{ alignSelf: 'center' }}>
                        <Badge color={c.error}>Failed</Badge>
                    </View>
                )}
            </Button>
            {open && (
                <View style={{ gap: layout.space }}>
                    <Detail title="Arguments" text={call.arguments} copyTitle="Copy arguments" empty="The bot sent no arguments." />
                    <Detail
                        title={call.failed ? 'Error' : 'Result'}
                        text={call.result}
                        copyTitle={call.failed ? 'Copy error' : 'Copy result'}
                        empty="No result was recorded for this call."
                    />
                </View>
            )}
        </View>
    )
}
