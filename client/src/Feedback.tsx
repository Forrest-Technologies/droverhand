import React, { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { AccessibilityInfo, Platform, View } from 'react-native'
import { linux } from './hostPlatform'
import { feedback, useTheme } from './theme'
import { Button, Problem, T, s } from './ui'

export function Pending({ children, focus, slow = 'Still waiting for the server.' }: {
    children?: string
    focus?: boolean
    slow?: string
}) {
    const [delayed, set] = useState(false)
    useEffect(() => {
        set(false)
        const timer = setTimeout(() => {
            set(true)
            if (Platform.OS === 'ios') AccessibilityInfo.announceForAccessibility(slow)
        }, feedback.slow)
        return () => clearTimeout(timer)
    }, [children, slow])
    if (!children && !delayed) return null
    const status = (
        <View accessibilityLiveRegion="polite">
            {children && <T kind="sub">{children}</T>}
            {delayed && <T kind="sub">{slow}</T>}
        </View>
    )
    return focus && children ? <FocusTarget label={children}>{status}</FocusTarget> : status
}

export function Recovery({ text, action }: {
    text: string
    action?: { title: string; press: () => void }
}) {
    return (
        <FocusTarget label={text}>
            <Problem text={text} />
            {action && <Button {...action} />}
        </FocusTarget>
    )
}

export function Disclosure({ title, label = title, children }: {
    title: string
    /** Tells it apart for a screen reader when others have the same title. */
    label?: string
    children: React.ReactNode
}) {
    const [open, toggle] = useState(false)
    const c = useTheme()
    return (
        <View style={s.group}>
            <Button title={label} expanded={open} press={() => toggle(!open)}
                style={[s.row, { backgroundColor: c.panel }]}>
                <View style={s.fill}><T kind="name">{title}</T></View>
                <T kind="sub" color={c.intent}>{open ? 'Hide' : 'Show'}</T>
            </Button>
            {open && children}
        </View>
    )
}

/** Browsers, Windows and Linux leave the keyboard nowhere when a focused control goes away. */
export const movesFocus = Platform.OS === 'web' || Platform.OS === 'windows' || linux

// Restore focus only to a mounted control. Passive refreshes must not move it.
export function focusControl(target: object | null) {
    // React Native 0.85 types a scroll view's ref as a component. It is a host view at run time.
    const node = target as React.ComponentRef<typeof View> | null
    if (!node) return
    if (movesFocus) node.focus()
    else AccessibilityInfo.sendAccessibilityEvent(node, 'focus')
}

// Focus a new view after its triggering control unmounts. Never take focus on a background refresh.
export function FocusTarget({ label, children }: { label: string; children: React.ReactNode }) {
    const ref = useRef<React.ComponentRef<typeof View>>(null)
    useLayoutEffect(() => {
        if (movesFocus) ref.current?.focus()
    }, [])
    return (
        <View ref={ref} accessibilityLabel={label} {...(movesFocus ? { tabIndex: -1 as const } : {})}>
            {children}
        </View>
    )
}
