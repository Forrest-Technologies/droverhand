import React from 'react'
import { announcer, textOf } from '../src/windowsLive'

// React Native for Windows 0.85 stores accessibilityLiveRegion but tells Narrator nothing when the
// text inside changes. View.js marks the region and Text.js says its own words here.
const Region = React.createContext(null)
const Screen = React.createContext(null)
const controls = ['button', 'link', 'switch', 'tab', 'radio', 'checkbox', 'togglebutton', 'menuitem']

/** Tells the regions inside whether they came with the screen or later. */
export function ScreenPart({ children }) {
    const part = React.useRef({ settled: false })
    React.useEffect(() => { part.current.settled = true }, [])
    return <Screen.Provider value={part.current}>{children}</Screen.Provider>
}

// What a region holds when its screen opens is not news. An alert is, and so is a region that comes
// later, because much of the app adds a message together with its region.
function Live({ alert, children }) {
    const screen = React.useContext(Screen)
    const region = React.useRef(null)
    region.current ??= { news: alert || !!screen?.settled }
    React.useEffect(() => { region.current.news = true }, [])
    return <Region.Provider value={region.current}>{children}</Region.Provider>
}

const changes = announcer((text) => {
    require('react-native-windows/Libraries/Components/AccessibilityInfo/AccessibilityInfo').default.announceForAccessibility(text)
})

/** Marks a view that is a live region. The name of a control inside one is not a message, unless it says what it waits for. */
export function inRegion({ accessibilityLiveRegion: region, 'aria-live': live = region, accessibilityRole, role = accessibilityRole, 'aria-busy': busy }, view) {
    const alert = role === 'alert' || live === 'assertive'
    if (alert || live === 'polite') return <Live alert={alert}>{view}</Live>
    return controls.includes(role) && !busy ? <Region.Provider value={null}>{view}</Region.Provider> : view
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
