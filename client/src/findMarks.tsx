// Paints the places find has found where the conversation draws them. Marks never change a line's
// height or width, and the current one is underlined so that color does not carry it alone.
import React, { createContext, useContext, useMemo } from 'react'
import { Platform, Text } from 'react-native'
import type { Marks } from './conversationFind'
import type { MatchPlace } from './findPlatform'
import { cut } from './textFinder'
import { useTheme } from './theme'
import { T } from './ui'

type Place = React.RefObject<MatchPlace | undefined>
export const Found = createContext<(Marks & { place: Place }) | undefined>(undefined)

/** Holds one message's marks for the parts drawn inside it. */
export function FoundIn({ marks, place, children }: { marks?: Marks; place: Place; children: React.ReactNode }) {
    const found = useMemo(() => marks && { ...marks, place }, [marks, place])
    return <Found.Provider value={found}>{children}</Found.Provider>
}

/** The current match, when it is in this message. */
export const useCurrentMatch = () => useContext(Found)?.current

/** A part's text with its matches marked. `offset` is where the text stands in the part. */
export function Marked({ part = '', text, offset = 0 }: { part?: string; text: string; offset?: number }) {
    const c = useTheme()
    const ranges = useContext(Found)?.parts.get(part)
    if (!ranges) return text
    return cut(text, offset, ranges).map((piece, index) => {
        if (!piece.match) return piece.text
        const current = piece.match === 'current'
        return (
            <Text key={index} {...(current && Platform.OS === 'web' ? { dataSet: { find: 'current' } } : {})}
                style={current ? { color: c.on, backgroundColor: c.intent, textDecorationLine: 'underline' }
                    : { color: c.intent, backgroundColor: c.over }}>
                {piece.text}
            </Text>
        )
    })
}

/** For the text that draws a whole part, so its current match can be brought into view. */
export function useMatchPlace(part: string | undefined, length: number, offset = 0) {
    const found = useContext(Found)
    const start = found?.current?.part === part ? found?.current?.start : undefined
    if (!found || start === undefined) return
    return (node: MatchPlace['node'] | null) => {
        found.place.current = node ? { node, share: (offset + start) / length } : undefined
    }
}

type Words = Omit<React.ComponentProps<typeof T>, 'children' | 'ref'> & { after?: string }

/** A line or paragraph that find can mark. A cut-off line shows all its words while it holds the current match. */
export function FoundWords({ part, text, after, one, lines, ...words }: Words & { part?: string; text: string }) {
    const place = useMatchPlace(part, text.length)
    if (part === undefined) return <T {...words} one={one} lines={lines}>{text}{after}</T>
    return (
        <T {...words} ref={place} one={one && !place} lines={place ? undefined : lines}>
            <Marked part={part} text={text} />{after}
        </T>
    )
}
