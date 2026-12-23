import React from 'react'
import { announcer, textOf } from '../src/windowsLive'

// React Native for Windows 0.85 stores accessibilityLiveRegion but tells Narrator nothing when the
// text inside changes. View.js marks the region and Text.js says its own words here.
export const LiveRegion = React.createContext(false)

const changes = announcer((text) => {
    require('react-native-windows/Libraries/Components/AccessibilityInfo/AccessibilityInfo').default.announceForAccessibility(text)
})

export function isLive({ accessibilityLiveRegion: region, 'aria-live': live = region, accessibilityRole, role = accessibilityRole }) {
    return role === 'alert' || live === 'polite' || live === 'assertive'
}

export function useAnnouncement({ children, accessibilityLabel }, nested) {
    const live = React.useContext(LiveRegion) && !nested
    const owner = React.useRef(null)
    const text = live ? accessibilityLabel ?? textOf(children) : ''
    React.useEffect(() => {
        if (!live) return
        owner.current ??= {}
        changes.changed(owner.current, text)
    }, [live, text])
    React.useEffect(() => () => { if (owner.current) changes.gone(owner.current) }, [])
}
