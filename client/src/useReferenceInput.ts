import { watchReplacement } from './referenceEdits'
import { useEffectEvent, useLayoutEffect, useRef, type ComponentRef, type RefObject } from 'react'
import { Platform, type TextInput } from 'react-native'
import type { Draft, Selection } from './composerReferences'

type Edit = { data: string | null }
type Field = {
    selectionEnd: number
    value: string
    addEventListener(type: 'input', listener: (edit: Edit) => void): void
    removeEventListener(type: 'input', listener: (edit: Edit) => void): void
}

/** A paste replaces marks even if the selected characters are unchanged. */
export function useReferenceInput(
    field: RefObject<ComponentRef<typeof TextInput> | null>,
    selection: RefObject<Selection | undefined>,
    { text, marks }: Draft,
    change: (value: string) => void,
) {
    const stop = useRef<(() => void) | undefined>(undefined)
    const replaced = useEffectEvent((range: Selection) => {
        if (!marks.some(mark => range.start < mark.start + 1 + mark.name.length && range.end > mark.start)) return
        selection.current = range
        change(text)
    })
    useLayoutEffect(() => () => stop.current?.(), [])
    useLayoutEffect(() => {
        if (Platform.OS !== 'web' || !field.current) return
        const node = field.current as unknown as Field
        function replace({ data }: Edit) {
            if (node.value !== text) return
            // A browser can deliver input before it reports the selection.
            const end = node.selectionEnd
            if (data && text.slice(end - data.length, end) === data)
                selection.current = { start: end - data.length, end }
            const range = selection.current
            if (range && range.start !== range.end) replaced(range)
        }
        node.addEventListener('input', replace)
        return () => node.removeEventListener('input', replace)
    })
    return () => {
        if (Platform.OS === 'android' && field.current) {
            stop.current?.()
            stop.current = watchReplacement(field.current, replaced)
        }
    }
}
