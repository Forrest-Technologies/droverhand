import React from 'react'
import { announcer, textOf } from '../src/windowsLive'

// React Native for Windows 0.85 stores accessibilityLiveRegion but tells Narrator nothing when the
// text inside changes. View.js marks the region and Text.js says its own words here.
const Region = React.createContext(null)
const controls = ['button', 'link', 'switch', 'tab', 'radio', 'checkbox', 'togglebutton', 'menuitem']

// As in a browser, what a region already holds when it appears is not news. An alert is.
function Live({ alert, children }) {
    const region = React.useRef({ news: alert })
    React.useEffect(() => { region.current.news = true }, [])
    return <Region.Provider value={region.current}>{children}</Region.Provider>
}

const changes = announcer((text) => {
    require('react-native-windows/Libraries/Components/AccessibilityInfo/AccessibilityInfo').default.announceForAccessibility(text)
})

/** Marks a view that is a live region. The name of a control inside one is not a message. */
export function inRegion({ accessibilityLiveRegion: region, 'aria-live': live = region, accessibilityRole, role = accessibilityRole }, view) {
    const alert = role === 'alert' || live === 'assertive'
    if (alert || live === 'polite') return <Live alert={alert}>{view}</Live>
    return controls.includes(role) ? <Region.Provider value={null}>{view}</Region.Provider> : view
}

export function useAnnouncement({ children, accessibilityLabel }, nested) {
    const region = React.useContext(Region)
    const live = !!region && !nested
    const owner = React.useRef(null)
    const text = live ? accessibilityLabel ?? textOf(children) : ''
    React.useEffect(() => {
        if (!live) return
        owner.current ??= {}
        if (region.news) changes.changed(owner.current, text)
    }, [live, text])
    React.useEffect(() => () => { if (owner.current) changes.gone(owner.current) }, [])
}
