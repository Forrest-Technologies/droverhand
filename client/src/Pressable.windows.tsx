import React, { useState } from 'react'
import { Pressable as Base, type AccessibilityActionEvent, type GestureResponderEvent, type PressableStateCallbackType } from 'react-native'

type Props = React.ComponentProps<typeof Base>

const actions = [{ name: 'expand' }, { name: 'collapse' }, { name: 'select' }, { name: 'toggle' }]

/** React Native for Windows lets Narrator press a control only when it handles these events itself. */
export function Pressable(props: Props) {
    const state = props.accessibilityState
    const { style } = props
    const [hovered, hover] = useState(false)
    const usable = !!props.onPress && !props.disabled
    // Windows offers each action as a control pattern, so name only those the state supports.
    const offered = actions.filter(({ name }) => name === 'toggle' ? state?.checked !== undefined
        : name === 'select' ? state?.selected !== undefined : state?.expanded !== undefined)
    // No caller reads the position of a press.
    const press = () => props.onPress?.({} as GestureResponderEvent)
    return (
        <Base
            {...props}
            // React Native for Windows reports the mouse but leaves it out of the style.
            {...(typeof style === 'function' && {
                style: (now: PressableStateCallbackType) => style({ ...now, hovered } as PressableStateCallbackType),
                onHoverIn: () => hover(true),
                onHoverOut: () => hover(false),
            })}
            {...(usable && {
                onAccessibilityTap: press,
                accessibilityActions: offered,
                onAccessibilityAction: (event: AccessibilityActionEvent) => {
                    const name = event.nativeEvent.actionName
                    if (name === 'expand' && state?.expanded || name === 'collapse' && !state?.expanded) return
                    if (offered.some((action) => action.name === name)) press()
                },
            })}
        />
    )
}
