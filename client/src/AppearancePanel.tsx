import React, { useRef, useState } from 'react'
import { Platform, View } from 'react-native'
import { useTheme, type Choice } from './theme'
import type { useAppearance } from './useAppearance'
import { T, Button, Problem, s } from './ui'

export default function AppearancePanel({
    catalog, appearance, saved, choose, save, saving, current, appearanceError, refresh, loading, unavailable, local,
    account, resetLocal, retryAccount,
}: ReturnType<typeof useAppearance>) {
    const c = useTheme()
    const [expanded, expand] = useState(false)
    const opener = useRef<React.ComponentRef<typeof View>>(null)
    const dirty = saved && (appearance.themeId !== saved.themeId ||
        appearance.mode !== saved.mode || appearance.accent !== saved.accent)
    const busy = saving || !saved
    const extension = current?.source !== undefined
    const wrap = [s.row, { flexWrap: 'wrap' as const, gap: s.rail.gap }]
    const extensions = catalog.filter(t => t.source !== undefined)
    function option(t: Choice) {
        const mode = appearance.mode === 'black' ? 'black' : c.light ? 'light' : 'dark'
        const swatch = t.variants[0][mode]
        const selected = current?.id === t.id
        return (
            <Button
                title={t.source ? t.name + ', ' + t.source : t.name}
                key={t.id}
                style={[s.item, { justifyContent: 'flex-start' }]}
                active={selected}
                disabled={busy}
                press={() => {
                    choose({ ...appearance, themeId: t.id, accent: 'theme' })
                    expand(false)
                    if (Platform.OS === 'web') requestAnimationFrame(() => opener.current?.focus())
                }}
            >
                <View style={[s.row, {
                    backgroundColor: swatch.base, padding: s.bar.paddingVertical,
                    gap: s.rail.gap, borderRadius: s.button.borderRadius,
                }]}>
                    {[swatch.intent, swatch.live, swatch.delegation ?? swatch.ink].map((color, i) => (
                        <View key={i} style={{
                            width: s.sub.fontSize, height: s.sub.fontSize,
                            borderRadius: s.button.borderRadius, backgroundColor: color,
                        }} />
                    ))}
                </View>
                <View style={s.fill}>
                    <T kind="name">{t.name}</T>
                    {!!t.intent && <T kind="sub">{t.intent}</T>}
                    {!!t.source && <T one kind="sub">{t.source}</T>}
                </View>
                {selected && <T color={c.live}>✓</T>}
            </Button>
        )
    }
    return (
        <>
            <T kind="name">Appearance</T>
            {saved && !account && (
                <Problem text="Couldn’t read your account theme. You can still save a local extension theme."
                    retry={dirty || saving ? undefined : retryAccount} />
            )}
            {!!appearanceError && <Problem text={appearanceError} />}
            {!current && !loading && !unavailable && !!catalog.length && (
                <T kind="sub">This theme isn’t available here. You’re seeing Daybreak.</T>
            )}
            <View style={wrap}>
                {(['system', 'light', 'dark', 'black'] as const).map(mode => (
                    <Button key={mode} disabled={busy} title={mode[0].toUpperCase() + mode.slice(1)}
                        active={appearance.mode === mode} press={() => choose({ ...appearance, mode })} />
                ))}
            </View>
            <View style={s.row}>
                <View style={s.fill} accessibilityLiveRegion="polite">
                    <T kind="name">Theme</T>
                    <T kind="sub">{current?.name || 'Daybreak'}</T>
                    {extension && !dirty && local && <T kind="sub">Saved on this device</T>}
                </View>
                <Button ref={opener} title={expanded ? 'Hide themes' : 'Choose theme'}
                    disabled={busy} press={() => {
                        if (!expanded) void refresh()
                        expand(!expanded)
                    }} />
            </View>
            {expanded && catalog.filter(t => t.source === undefined).map(option)}
            {expanded && <T kind="name">From this space’s extensions</T>}
            {unavailable ? <Problem text="Couldn’t load extension themes. You can still use a built-in theme." retry={() => refresh()} />
                : expanded && (loading ? <T kind="sub">Loading themes…</T>
                    : extensions.length ? extensions.map(option) : <T kind="sub">No extension themes available.</T>)}
            {current && current.variants.length > 1 && (
                <>
                    <T kind="name">Accent</T>
                    <View style={wrap}>
                        {current.variants.map(v => (
                            <Button key={v.id} title={v.name} active={v.id === appearance.accent}
                                disabled={busy} press={() => choose({ ...appearance, accent: v.id })} />
                        ))}
                    </View>
                </>
            )}
            {local && account && !expanded && !dirty && (
                <Button title="Use account theme" disabled={busy} press={resetLocal} />
            )}
            {dirty && <>
                <T kind="sub">{!current ? 'Choose an available theme to save this preview.'
                    : extension ? 'Preview for this space on this device.'
                    : 'Preview on this device. Saving updates your account across spaces.'}</T>
                <View style={wrap}>
                    <Button title="Discard" disabled={busy} press={() => choose(saved)} />
                    <Button title={saving ? 'Saving…' : extension ? 'Save on this device' : 'Save for account'}
                        primary disabled={busy || !current || (extension ? loading : !account)} press={save} />
                </View>
            </>}
        </>
    )
}
