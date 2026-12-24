import type { Question } from './confirm'
import { windowsModule } from './windowsNative'

const native = windowsModule<{
    confirm(title: string, detail: string, keep: string, action: string): Promise<boolean>
}>('Drover')

/** React Native's own alert on Windows gives Enter to the action and ignores Esc. */
export function confirm({ title, detail = '', keep, action }: Question, act: () => void) {
    // A question that cannot be shown was not answered, so nothing happens.
    native.confirm(title, detail, keep, action).then((agreed) => { if (agreed) act() }, () => {})
}
