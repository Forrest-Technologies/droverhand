import React, { createContext, useContext, useImperativeHandle } from 'react'
import { Modal } from 'react-native'
import type { Setting } from './screenRoutes'

type Navigation = {
    panel?: Setting
    choose: (panel?: Setting) => void
    dismiss: React.RefObject<(() => void) | null>
}
export const ScreenNavigation = createContext<Navigation | null>(null)

export function useSettings() {
    return useContext(ScreenNavigation)!
}

// Browser Back asks the open screen to close just as Escape does. Its own busy,
// nested-view and unsaved-change checks still decide whether that closes it.
export function ScreenModal(props: Omit<React.ComponentProps<typeof Modal>, 'onRequestClose'> & { onRequestClose: () => void }) {
    const navigation = useContext(ScreenNavigation)
    useImperativeHandle(navigation?.dismiss, () => props.onRequestClose)
    return <Modal {...props} />
}
