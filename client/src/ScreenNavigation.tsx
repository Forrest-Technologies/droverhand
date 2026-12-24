import React, { createContext, useContext, useImperativeHandle } from 'react'
import { Platform, View, useWindowDimensions } from 'react-native'
import { Modal } from './Modal'
import type { SettingsLayout } from './desktop'
import { Theme, layout, useTheme } from './theme'
import type { Setting } from './screenRoutes'

type Navigation = {
    panel?: Setting
    choose: (panel?: Setting) => void
    dismiss: React.RefObject<(() => void) | null>
}
export const NavigationContext = createContext<Navigation | null>(null)

export function ScreenNavigation({ navigation, settings, children }: {
    navigation: Navigation
    settings?: SettingsLayout
    children: React.ReactNode
}) {
    const c = useTheme()
    return (
        <Theme.Provider value={settings ? { ...c, settings } : c}>
            <NavigationContext.Provider value={navigation}>{children}</NavigationContext.Provider>
        </Theme.Provider>
    )
}

export function useSettings() {
    return useContext(NavigationContext)!
}

// Browser Back asks the open screen to close just as Escape does. Its own busy,
// nested-view and unsaved-change checks still decide whether that closes it.
export function useDismissal(close: () => void) {
    const navigation = useContext(NavigationContext)
    useImperativeHandle(navigation?.dismiss, () => close)
}

export function ScreenModal(props: Omit<React.ComponentProps<typeof Modal>, 'onRequestClose'> & { onRequestClose: () => void }) {
    useDismissal(props.onRequestClose)
    return <Inspector {...props} />
}

// Native Modal owns focus and Back. Resizing changes only the width of the
// sheet, keeping the same editor, scroll position and pending confirmation.
export function Inspector({ children, ...props }: React.ComponentProps<typeof Modal>) {
    const c = useTheme()
    const { width, fontScale } = useWindowDimensions()
    // A Windows dialog is already a window of this width.
    const side = Platform.OS !== 'windows' && width / fontScale >= layout.phone
    return (
        <Modal {...props} transparent={side} presentationStyle={side ? 'overFullScreen' : props.presentationStyle}>
            <View style={{ flex: 1, backgroundColor: c.surfaces?.scrim ?? c.panel }}>
                <View style={{
                    flex: 1, width: side ? c.settings?.inspector ?? layout.inspector : '100%', alignSelf: 'flex-end',
                    backgroundColor: c.base, borderLeftWidth: side ? layout.line : 0, borderColor: c.line,
                }}>
                    {children}
                </View>
            </View>
        </Modal>
    )
}

/**
 * A layout effect that goes among the children of a dialog. On Linux those are drawn after the
 * component that opens the dialog, so an effect of that component does not find them yet.
 */
export function WhenDrawn({ run, after }: { run: () => void; after: React.DependencyList }) {
    React.useLayoutEffect(run, after)
    return null
}
