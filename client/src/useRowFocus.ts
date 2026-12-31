import { useLayoutEffect, useRef } from 'react'
import type { FlatList, View } from 'react-native'
import { focusControl } from './Feedback'

type Node = React.ComponentRef<typeof View>

/** Puts the focus on a row of a list that draws only the rows near the screen. A row that is not there yet takes it when it comes. */
export function useRowFocus<Row extends { key: string } | { id: string }>(rows: readonly Row[]) {
    const list = useRef<FlatList<Row>>(null)
    const nodes = useRef(new Map<string, Node>())
    const wanted = useRef<string>(undefined)
    function bring() {
        const index = rows.findIndex(row => ('key' in row ? row.key : row.id) === wanted.current)
        if (index >= 0) list.current?.scrollToIndex({ index, animated: false, viewPosition: 0.5 })
    }
    useLayoutEffect(bring, [rows])
    return {
        list: {
            ref: list,
            onScrollToIndexFailed({ index, averageItemLength }: { index: number; averageItemLength: number }) {
                list.current?.scrollToOffset({ offset: index * averageItemLength, animated: false })
                // The rows around that place are drawn next. Then its real place is known.
                setTimeout(bring)
            },
        },
        land(key: string) {
            const node = nodes.current.get(key)
            wanted.current = node ? undefined : key
            if (node) focusControl(node)
            else bring()
        },
        drawn: (key: string) => nodes.current.has(key),
        hold: (key: string) => (node: Node | null) => {
            if (!node) return void nodes.current.delete(key)
            nodes.current.set(key, node)
            if (wanted.current !== key) return
            wanted.current = undefined
            focusControl(node)
        },
    }
}
