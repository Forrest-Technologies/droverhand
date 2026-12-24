import React from 'react'
import { Modal as Base, ScrollView, StyleSheet, View, findNodeHandle, useWindowDimensions, type ModalProps } from 'react-native'
import Host from 'react-native/Libraries/Modal/RCTModalHostViewNativeComponent'
import { layout, useTheme } from './theme'
import { windowsModule } from './windowsNative'

const native = windowsModule<{ dialogOpened(view: number, place: number): void; dialogClosed(view: number): void }>('Drover')

// The part of the app's window that a dialog covers.
const share = 0.92

// React Native adds a dialog's place in the page to each touch in it, but measures its buttons without it.
// Anywhere but in the corner of a view of its own, a click ends as soon as the mouse moves.
const corner = { position: 'absolute', left: 0, top: 0 } as const

let open = 0
const listeners = new Set<() => void>()

function subscribe(listener: () => void) {
    listeners.add(listener)
    return () => void listeners.delete(listener)
}

function count(change: number) {
    open += change
    for (const listener of listeners) listener()
}

/** Dims the window of the app behind a dialog, which is a window of its own. */
export function DialogShade() {
    const c = useTheme()
    const shown = React.useSyncExternalStore(subscribe, () => open > 0)
    if (!shown || !c.surfaces) return null
    return <View pointerEvents="none" accessible={false} style={[StyleSheet.absoluteFill, { backgroundColor: c.surfaces.scrim }]} />
}

/**
 * Windows opens a dialog as a window of its own. React Native's Modal makes that window nearly as
 * tall as the screen, so this one follows the size of the app's window.
 */
export function Modal({ children, visible = true, presentationStyle, accessibilityLabel, onRequestClose, onShow }: ModalProps) {
    const c = useTheme()
    const { width, height } = useWindowDimensions()
    const content = React.useRef<React.ComponentRef<typeof View>>(null)
    const place = React.useRef<React.ComponentRef<typeof View>>(null)
    const shown = React.useRef(0)
    React.useEffect(() => {
        if (!visible) return
        count(1)
        return () => {
            count(-1)
            native.dialogClosed(shown.current)
        }
    }, [visible])
    if (!visible) return null
    const wide = presentationStyle === 'fullScreen' ? width * share : c.settings?.inspector ?? layout.inspector
    return (
        <View collapsable={false} style={corner}>
            <Host
                ref={place}
                visible
                hideTitleBar
                title={accessibilityLabel}
                presentationStyle="fullScreen"
                onRequestClose={onRequestClose}
                onShow={(event) => {
                    // Without a focus inside, a dialog hears no key and Escape does not close it.
                    shown.current = findNodeHandle(content.current) ?? 0
                    native.dialogOpened(shown.current, findNodeHandle(place.current) ?? 0)
                    onShow?.(event)
                }}
                style={corner}
            >
                <Base.Context>
                    <ScrollView.Context.Provider value={null}>
                        <View
                            ref={content}
                            collapsable={false}
                            style={{
                                position: 'absolute', left: 0, top: 0, backgroundColor: c.base,
                                width: Math.round(Math.min(width, wide)), height: Math.round(height * share),
                            }}
                            onKeyDown={(event) => {
                                if (event.nativeEvent.key !== 'Escape') return
                                // A dialog that opened this one is its parent, and must stay open.
                                event.stopPropagation()
                                onRequestClose?.({} as never)
                            }}
                        >
                            {children}
                            {/* The window is taller than its content by the title bar it does not have. */}
                            <View accessible={false} style={{
                                position: 'absolute', left: 0, right: 0, top: '100%', height: layout.header, backgroundColor: c.base,
                            }} />
                        </View>
                    </ScrollView.Context.Provider>
                </Base.Context>
            </Host>
        </View>
    )
}
