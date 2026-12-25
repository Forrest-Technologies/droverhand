import type { TextInput } from 'react-native'
import { gtkCaret } from './gtkOffsets'
import { linux } from './hostPlatform'

/** Position the caret after replacing more than the person typed or erased. */
export function placeCaret(input: React.ComponentRef<typeof TextInput> | null, text: string, at: number) {
    const field = input as unknown as {
        setSelection?: (start: number, end: number) => void
        setSelectionRange?: (start: number, end: number) => void
    } | null
    if (field?.setSelectionRange) field.setSelectionRange(at, at)
    else {
        const offset = linux ? gtkCaret(text, at) : at
        field?.setSelection?.(offset, offset)
    }
}
