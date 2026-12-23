import React from 'react'
import { Modal as Base, ScrollView, View, useWindowDimensions, type ModalProps } from 'react-native'
import Host from 'react-native/Libraries/Modal/RCTModalHostViewNativeComponent'
import { layout, useTheme } from './theme'

// The part of the app's window that a dialog covers.
const share = 0.92

/**
 * Windows opens a dialog as a window of its own. React Native's Modal makes that window nearly as
 * tall as the screen, so this one follows the size of the app's window.
 */
export function Modal({ children, visible = true, presentationStyle, accessibilityLabel, onRequestClose, onShow }: ModalProps) {
    const c = useTheme()
    const { width, height } = useWindowDimensions()
    if (!visible) return null
    const wide = presentationStyle === 'fullScreen' ? width * share : layout.inspector
    return (
        <Host
            visible
            hideTitleBar
            title={accessibilityLabel}
            presentationStyle="fullScreen"
            onRequestClose={onRequestClose}
            onShow={onShow}
            style={{ position: 'absolute' }}
        >
            <Base.Context>
                <ScrollView.Context.Provider value={null}>
                    <View
                        collapsable={false}
                        style={{
                            position: 'absolute', left: 0, top: 0, backgroundColor: c.base,
                            width: Math.round(Math.min(width, wide)), height: Math.round(height * share),
                        }}
                        onKeyDown={(event) => {
                            if (event.nativeEvent.key === 'Escape') onRequestClose?.({} as never)
                        }}
                    >
                        {children}
                    </View>
                </ScrollView.Context.Provider>
            </Base.Context>
        </Host>
    )
}
