import React, { useEffect, useRef, useState } from 'react'
import { View } from 'react-native'
import { fileSharing, type StoredFile } from './client'
import { Pending } from './Feedback'
import { maxShareBytes } from './fileSharing'
import { sizeWords } from './attachmentBounds'
import { Button, s, T } from './ui'
import { cardLayout, useTheme } from './theme'

export default function ShareFile({ file }: { file: StoredFile }) {
    const sharing = fileSharing()
    const c = useTheme()
    const active = useRef<AbortController | null>(null)
    const [state, setState] = useState<'idle' | 'preparing' | 'cancelled' | 'failed'>('idle')
    useEffect(() => () => active.current?.abort(), [])
    if (!sharing) return null
    if (file.size > maxShareBytes) return (
        <T kind="sub">Sharing is limited to {sizeWords(maxShareBytes)}. Save the file to share it from your device.</T>
    )
    const busy = state === 'preparing'
    async function share() {
        if (active.current) {
            active.current.abort()
            return
        }
        const controller = new AbortController()
        active.current = controller
        setState('preparing')
        try {
            await sharing?.share(file, controller)
            // The host can confirm handoff, but only the other app knows the outcome.
            setState(controller.signal.aborted ? 'cancelled' : 'idle')
        } catch {
            setState(controller.signal.aborted ? 'cancelled' : 'failed')
        } finally {
            active.current = null
        }
    }
    return (
        <View style={[s.row, { flexWrap: 'wrap' }]}>
            <Button title={busy ? 'Cancel share' : 'Share file'} press={share} style={{ backgroundColor: c.card }} />
            <View style={{ flexBasis: cardLayout.fieldWidth, flexGrow: 1 }} accessibilityLiveRegion="polite">
                {busy ? (
                    <Pending slow="Still preparing a copy. You can cancel and try again.">Preparing file…</Pending>
                ) : state === 'failed' ? (
                    <View accessibilityRole="alert">
                        <T kind="sub" color={c.error}>Couldn’t share this file. Try again or save a copy.</T>
                    </View>
                ) : <T kind="sub">{state === 'cancelled' ? 'Share cancelled.' : 'Choose an app to share a copy.'}</T>}
            </View>
        </View>
    )
}
