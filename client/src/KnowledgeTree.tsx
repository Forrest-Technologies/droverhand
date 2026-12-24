import React, { useImperativeHandle, useRef, useState } from 'react'
import { FlatList, Platform, View } from 'react-native'
import { focusControl } from './Feedback'
import { counted, treeStep, type TreeRow } from './knowledge'
import { Pressable } from './Pressable'
import { layout, useTheme } from './theme'
import { Icon, T, listKeys, s } from './ui'

type Node = React.ComponentRef<typeof View>
export type TreeFocus = { focus: (page?: string) => void }

type Props = {
    ref?: React.Ref<TreeFocus>
    rows: TreeRow[]
    selected?: string
    open: (folder: string, open: boolean) => void
    choose: (page: string) => void
}

/** Folders and pages in one tree, and one stop for the Tab key. */
export default function KnowledgeTree({ ref, rows, selected, open, choose }: Props) {
    const list = useRef<FlatList<TreeRow>>(null)
    const nodes = useRef(new Map<string, Node>())
    const wanted = useRef<string>(undefined)
    const [last, hold] = useState<string>()
    const stop = [last, selected, rows[0]?.key].find(key => rows.some(row => row.key === key))
    function land(at: number) {
        const { key } = rows[at]
        hold(key)
        const node = nodes.current.get(key)
        if (node) return focusControl(node)
        // The row is not drawn yet. It takes the focus when it is.
        wanted.current = key
        list.current?.scrollToIndex({ index: at, animated: false, viewPosition: 0.5 })
    }
    useImperativeHandle(ref, () => ({
        focus(page) {
            const at = rows.findIndex(row => row.key === page)
            if (rows.length) land(at < 0 ? Math.max(0, rows.findIndex(row => row.key === stop)) : at)
        },
    }))
    function press(at: number, key: string) {
        const step = treeStep(rows, at, key)
        if (!step) return false
        if ('to' in step) land(step.to)
        else if ('choose' in step) choose(step.choose)
        else open('open' in step ? step.open : step.close, 'open' in step)
        return true
    }
    return (
        <View style={s.fill} {...(Platform.OS === 'web' ? { role: 'tree' as const, 'aria-label': 'Pages' } : {})}>
            <FlatList ref={list} data={rows} keyExtractor={row => row.key} extraData={[stop, selected]}
                initialNumToRender={40} keyboardShouldPersistTaps="handled"
                contentContainerStyle={{ padding: layout.gap }}
                onScrollToIndexFailed={({ index, averageItemLength }) =>
                    list.current?.scrollToOffset({ offset: index * averageItemLength, animated: false })}
                renderItem={({ item, index }) => (
                    <TreeLine row={item} stop={item.key === stop} selected={item.key === selected}
                        hold={node => {
                            if (!node) return void nodes.current.delete(item.key)
                            nodes.current.set(item.key, node)
                            if (wanted.current !== item.key) return
                            wanted.current = undefined
                            focusControl(node)
                        }}
                        focus={() => hold(item.key)} press={key => press(index, key)} />
                )} />
        </View>
    )
}

type Press = { nativeEvent: { key: string; ctrlKey?: boolean; metaKey?: boolean; altKey?: boolean }; preventDefault: () => void }

function TreeLine({ row, stop, selected, hold, focus, press }: {
    row: TreeRow
    stop: boolean
    selected: boolean
    hold: (node: Node | null) => void
    focus: () => void
    press: (key: string) => boolean
}) {
    const c = useTheme()
    const folder = row.kind === 'folder'
    const unchecked = !folder && row.page.tainted
    const name = folder ? `${row.name}, ${counted(row.pages, 'page')}` : row.page.title + (unchecked ? ', not checked' : '')
    const onKeyDown = (event: Press) => {
        const { key, ctrlKey, metaKey, altKey } = event.nativeEvent
        // Enter is already a press of the row, and so is Space on Windows.
        if (key === 'Enter' || key === ' ' && Platform.OS === 'windows') return
        if (!ctrlKey && !metaKey && !altKey && press(key)) event.preventDefault()
    }
    return (
        <Pressable ref={hold} accessibilityLabel={name} onPress={() => { press('Enter') }} onFocus={focus}
            {...(Platform.OS === 'web' ? {
                role: 'treeitem' as const,
                tabIndex: stop ? 0 as const : -1 as const,
                'aria-level': row.level,
                'aria-selected': selected,
                'aria-expanded': folder ? row.open : undefined,
                onKeyDown,
            } : {
                accessibilityRole: 'button', accessibilityState: { selected, expanded: folder ? row.open : undefined },
                ...(Platform.OS === 'windows' ? { onKeyDown, keyDownEvents: listKeys } : {}),
            })}
            style={({ pressed, hovered }: { pressed: boolean; hovered?: boolean }) => [s.row, {
                minHeight: layout.target, paddingVertical: layout.small, paddingRight: layout.gap,
                paddingLeft: layout.gap + Math.min(row.level - 1, 8) * layout.inset,
                borderRadius: layout.control, outlineColor: c.sub,
                backgroundColor: pressed || selected ? c.over : hovered ? c.card : 'transparent',
            }]}>
            {folder && <View style={{ transform: [{ rotate: row.open ? '90deg' : '0deg' }] }}>
                <Icon name="Next" size={layout.smallIcon} color={c.sub} />
            </View>}
            <View style={s.fill}>
                <T kind={selected ? 'name' : 'body'} color={selected ? c.intent : folder ? c.ink : c.sub} one>
                    {folder ? row.name : row.page.title}
                </T>
                {!folder && row.showPath && <T kind="sub" one>{row.page.path}</T>}
            </View>
            {unchecked && <T kind="sub" color={c.warning}>Not checked</T>}
        </Pressable>
    )
}
