import { useCallback, useEffect, useRef, useState } from 'react'
import type { Request } from './client'
import { extensionChoices } from './spaceThemes'
import { initial, type Appearance, type Choice } from './theme'
import type { SpaceThemeFile } from './view'

// Owned by a single keyed workspace. A local selection never supplies colors or theme files.
export function useAppearance(request: Request, builtins: Choice[]) {
    const [extensions, offer] = useState<Choice[]>([])
    const [loading, load] = useState(true)
    const [unavailable, failed] = useState(false)
    const [account, setAccount] = useState<Appearance>()
    const [saved, commit] = useState<Appearance>()
    const [appearance, preview] = useState(initial)
    const [attempt, retry] = useState(0)
    const [appearanceError, report] = useState('')
    const [local, remember] = useState(false)
    const [saving, working] = useState(false)
    const revision = useRef(0)
    const refresh = useCallback(async (removed = false) => {
        if (removed) offer([])
        const current = ++revision.current
        load(true)
        failed(false)
        try {
            const records = await request<SpaceThemeFile[]>('spaceThemes')
            if (current === revision.current) offer(extensionChoices(records))
        } catch {
            if (current === revision.current) {
                offer([])
                failed(true)
            }
        } finally {
            if (current === revision.current) load(false)
        }
    }, [request])
    useEffect(() => {
        let active = true
        commit(undefined)
        report('')
        const remoteChoice = request<Appearance | null>('appearance')
        const device = request<Appearance | null>('deviceTheme')
        void refresh()
        Promise.allSettled([remoteChoice, device]).then(([remote, here]) => {
            if (!active) return
            const override = here.status === 'fulfilled' ? here.value : null
            // A server preference must never activate an extension with a matching id in another space.
            const value = remote.status === 'fulfilled' ? remote.value ?? initial : initial
            const preference = builtins.some(item => item.id === value.themeId)
                ? value : { ...value, themeId: initial.themeId, accent: initial.accent }
            const selected = override ?? preference
            if (here.status === 'rejected') report('Couldn’t read the theme saved on this device.')
            if (remote.status === 'fulfilled') setAccount(preference)
            remember(!!override || here.status === 'rejected')
            preview(selected)
            commit(selected)
        })
        return () => {
            active = false
            ++revision.current
        }
    }, [request, refresh, attempt, builtins])

    const catalog = [...builtins, ...extensions.filter(item => !builtins.some(b => b.id === item.id))]
    const current = catalog.find(item => item.id === appearance.themeId)
    function choose(value: Appearance) {
        report('')
        preview(value)
    }
    async function resetLocal() {
        if (saving || !account) return
        working(true)
        try {
            await request('deviceTheme', { choice: null })
            choose(account)
            commit(account)
            remember(false)
        } catch {
            report('Couldn’t clear the local theme. Try again.')
        } finally {
            working(false)
        }
    }
    async function save() {
        if (saving || !current || (!account && current.source === undefined)) return
        working(true)
        report('')
        try {
            if (current.source !== undefined) {
                await request('deviceTheme', { choice: appearance })
                remember(true)
            } else {
                const updated = await request<Appearance>('setAppearance', {
                    ...appearance, liveness: account?.liveness ?? appearance.liveness,
                })
                setAccount(updated)
                if (local) {
                    try {
                        await request('deviceTheme', { choice: null })
                        remember(false)
                    } catch {
                        if (saved) preview(saved)
                        report('Your account was updated. Choose Use account theme to clear the local choice.')
                        return
                    }
                }
            }
            commit(appearance)
        } catch {
            report('Couldn’t save this theme. Your preview is still here. Try saving again.')
        } finally {
            working(false)
        }
    }
    return {
        appearance, saved, choose, save, saving, current, catalog, appearanceError, refresh,
        loading, unavailable, local, account, resetLocal, retryAccount: () => retry(attempt + 1),
    }
}
