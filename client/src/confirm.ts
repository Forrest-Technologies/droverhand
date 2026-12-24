import { Alert } from 'react-native'

export type Question = { title: string; detail?: string; keep: string; action: string }

/** Asks before an action that cannot be undone. */
export function confirm({ title, detail, keep, action }: Question, act: () => void) {
    Alert.alert(title, detail, [
        { text: keep, style: 'cancel' },
        { text: action, style: 'destructive', onPress: act },
    ])
}
