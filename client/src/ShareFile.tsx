import React, { useEffect, useRef, useState } from 'react'
import { View } from 'react-native'
import { fileSharing, type StoredFile } from './client'
import { Button, Problem, s, T } from './ui'
import { useTheme } from './theme'

export default function ShareFile({ file }: { file: StoredFile }) {
    const sharing = fileSharing()
    const c = useTheme()
    const active = useRef<AbortController | null>(null)
    const [busy, wait] = useState(false)
    const [failed, fail] = useState(false)
    useEffect(() => () => active.current?.abort(), [])
    if (!sharing) return null
    async function share() {
        if (active.current) {
            active.current.abort()
            return
        }
        const controller = new AbortController()
        active.current = controller
        wait(true)
        fail(false)
        try {
            await sharing?.share(file, controller)
        } catch {
            if (!controller.signal.aborted) fail(true)
        } finally {
            active.current = null
            wait(false)
        }
    }
    return (
        <View style={s.group}>
            <View style={s.row}>
                <Button title={busy ? 'Cancel share' : 'Share file'} press={share} style={{ backgroundColor: c.card }} />
                {busy && <View style={s.fill}><T kind="sub">Preparing file…</T></View>}
            </View>
            {failed && <Problem text="Couldn’t share this file. Check the file and try again." />}
        </View>
    )
}
