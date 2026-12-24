import React from 'react'
import { Modal as Base, type ModalProps } from 'react-native'
import { Found } from './findMarks'
import { NotificationContent } from './NotificationChoices'
import { PageLinks } from './pageLinks'
import { NavigationContext } from './ScreenNavigation'
import { Theme } from './theme'
import { Characters, Pictures } from './ui'

let dialogs: ReadonlyMap<string, React.ReactNode> = new Map()
const listeners = new Set<() => void>()

function subscribe(listener: () => void) {
    listeners.add(listener)
    return () => void listeners.delete(listener)
}

function put(id: string, dialog: React.ReactNode) {
    if (!dialog && !dialogs.has(id)) return
    const next = new Map(dialogs)
    if (dialog) next.set(id, dialog)
    else next.delete(id)
    dialogs = next
    for (const listener of listeners) listener()
}

/** Draws the open dialogs over the whole window, the last one on top. */
export function DialogShade() {
    const shown = React.useSyncExternalStore(subscribe, () => dialogs)
    return [...shown].map(([id, dialog]) => <React.Fragment key={id}>{dialog}</React.Fragment>)
}

/**
 * Basalt draws a dialog in the corner of the view that opens it, and what comes after that view
 * covers it. So DialogShade draws it, with what the dialog reads from the place where it was opened.
 */
export function Modal({ visible = true, ...props }: ModalProps) {
    const content = React.useContext(NotificationContent)
    const theme = React.useContext(Theme)
    const characters = React.useContext(Characters)
    const pictures = React.useContext(Pictures)
    const navigation = React.useContext(NavigationContext)
    const found = React.useContext(Found)
    const links = React.useContext(PageLinks)
    const id = React.useId()
    React.useLayoutEffect(() => {
        put(id, visible && (
            <Theme.Provider value={theme}>
                <Characters.Provider value={characters}>
                    <Pictures.Provider value={pictures}>
                        <NavigationContext.Provider value={navigation}>
                            <Found.Provider value={found}>
                                <PageLinks.Provider value={links}>
                                    <NotificationContent.Provider value={content}>
                                        <Base {...props} />
                                    </NotificationContent.Provider>
                                </PageLinks.Provider>
                            </Found.Provider>
                        </NavigationContext.Provider>
                    </Pictures.Provider>
                </Characters.Provider>
            </Theme.Provider>
        ))
    })
    React.useLayoutEffect(() => () => put(id, null), [id])
    return null
}
