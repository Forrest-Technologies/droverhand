import { useCallback, useEffect, useRef, useState } from 'react'
import { AccessibilityInfo } from 'react-native'
import type { Request } from './client'
import { defaultReading, sameTheme, type Reading } from './appearanceSettings'
import { builtinTheme } from './palette'
import { extensionChoices } from './spaceThemes'
import { initial, type Appearance, type Choice } from './theme'
import type { SpaceThemeFile } from './view'

export function useReducedMotion() {
    // Stay still until the host answers. A notification supersedes an outstanding initial read.
    const [reduced, set] = useState(true)
    useEffect(() => {
        let pending = true
        const sub = AccessibilityInfo.addEventListener('reduceMotionChanged', value => {
            pending = false
            set(value)
        })
        AccessibilityInfo.isReduceMotionEnabled().then(value => {
            if (pending) set(value)
        }).catch(() => {})
        return () => {
            pending = false
            sub.remove()
        }
    }, [])
    return reduced
}

// Owned by a single keyed workspace. A local selection never supplies colors or theme files.
export function useAppearance(request: Request, builtins: Choice[]) {
    const [extensions, offer] = useState<Choice[]>([])
    const [loading, load] = useState(true)
    const [unavailable, failed] = useState(false)
    const [account, setAccount] = useState<Appearance>()
    const [saved, commit] = useState<Appearance>()
    const [appearance, preview] = useState(initial)
    const [reading, setReading] = useState(defaultReading)
    const [savedReading, keepReading] = useState(defaultReading)
    const [attempt, retry] = useState(0)
    const [readError, readFailed] = useState(false)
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
        setAccount(undefined)
        report('')
        const remoteChoice = request<Appearance | null>('appearance')
        const device = request<Appearance | null>('deviceTheme')
        const text = request<Reading | null>('deviceTheme', { part: 'reading' })
        void refresh()
        Promise.allSettled([remoteChoice, device, text]).then(([remote, here, prefs]) => {
            if (!active) return
            const override = here.status === 'fulfilled' ? here.value : null
            // A server preference must never activate an extension with a matching id in another space.
            const value = remote.status === 'fulfilled' ? remote.value ?? initial : initial
            const preference = builtins.some(item => item.id === value.themeId)
                ? value : { ...value, themeId: builtinTheme().id, accent: initial.accent }
            const selected = override ?? preference
            const options = prefs.status === 'fulfilled' ? prefs.value ?? defaultReading : defaultReading
            readFailed(prefs.status === 'rejected' || here.status === 'rejected')
            if (remote.status === 'fulfilled') setAccount(preference)
            remember(!!override || here.status === 'rejected')
            preview(selected)
            commit(selected)
            setReading(options)
            keepReading(options)
        })
        return () => {
            active = false
            ++revision.current
        }
    }, [request, refresh, attempt, builtins])

    const catalog = [
        ...builtins.filter(item => item.id === initial.themeId),
        ...builtins.filter(item => item.id !== initial.themeId),
        ...extensions.filter(item => !builtins.some(b => b.id === item.id)),
    ]
    const current = catalog.find(item => item.id === appearance.themeId)
    const themeChanged = !!saved && !sameTheme(appearance, saved)
    const readingChanged = reading.readingScale !== savedReading.readingScale ||
        reading.avatarMotion !== savedReading.avatarMotion
    const forAccount = themeChanged && current?.source === undefined
    const canSave = !!saved && !saving && (readingChanged || themeChanged) &&
        (!themeChanged || (!!current && (forAccount ? !!account : !loading)))

    function choose(value: Appearance) {
        report('')
        preview(value)
    }
    function changeReading(value: Reading) {
        report('')
        setReading(value)
    }
    function discard() {
        if (!saved || saving) return
        choose(saved)
        setReading(savedReading)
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
        if (!canSave) return
        working(true)
        report('')
        try {
            if (forAccount && account) {
                const updated = await request<Appearance>('setAppearance', {
                    ...appearance, liveness: account.liveness,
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
                preview(updated)
                commit(updated)
            } else if (themeChanged) {
                await request('deviceTheme', { choice: appearance })
                remember(true)
                commit(appearance)
            }
            if (readingChanged) {
                try {
                    await request('deviceTheme', { part: 'reading', choice: reading })
                    keepReading(reading)
                } catch {
                    report((themeChanged ? 'Theme saved. ' : '') +
                        'Couldn’t save text and motion on this device. Try saving again.')
                }
            }
        } catch {
            report('Couldn’t save this theme. Your preview is still here. Try saving again.')
        } finally {
            working(false)
        }
    }
    return {
        appearance, saved, choose, save, saving, current, catalog, appearanceError, refresh,
        loading, unavailable, local, account, resetLocal, retryAccount: () => retry(attempt + 1),
        reading, readError, changeReading, discard, themeChanged, readingChanged, forAccount, canSave,
    }
}
