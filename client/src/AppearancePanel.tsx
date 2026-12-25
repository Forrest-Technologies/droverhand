import React, { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Platform, View } from 'react-native'
import { Options, ThemeChoices } from './AppearanceChoices'
import { previewTheme, sameTheme } from './appearanceSettings'
import { focusControl, Pending } from './Feedback'
import Reply from './Reply'
import { useSettings } from './ScreenNavigation'
import { ThemeMiniature } from './ThemeMiniature'
import { editor, useTheme, type Appearance } from './theme'
import type { useAppearance } from './useAppearance'
import { T, Button, Face, Problem, SettingSwitch, s } from './ui'

const modes = [
    { id: 'system', name: 'System' }, { id: 'light', name: 'Light' },
    { id: 'dark', name: 'Dark' }, { id: 'black', name: 'Black' },
] as const
const sizes = ([1, 1.25, 1.5, 2] as const).map(scale => ({
    id: String(scale), name: scale * 100 + '%', scale,
}))
type Settings = ReturnType<typeof useAppearance>

function ReadingPreview({ reading, changeReading, saving }: Settings) {
    const c = useTheme()
    const [playing, play] = useState(false)
    const reducedMotion = c.motion?.reduced ?? true
    const cycle = c.motion?.live === 'fade' && c.motion.breath ? c.motion.base : c.motion?.breath
    useEffect(() => {
        if (!playing) return
        if (!cycle) {
            play(false)
            return
        }
        const timer = setTimeout(() => play(false), cycle)
        return () => clearTimeout(timer)
    }, [playing, cycle])
    return (
        <View style={s.group}>
            <Options title="Message text size" items={sizes} selected={String(reading.readingScale)}
                disabled={saving} pick={item => changeReading({ ...reading, readingScale: item.scale })} />
            <View style={[s.row, { paddingVertical: editor.gap }]}>
                <View style={[s.fill, { gap: editor.small }]}>
                    <T kind="name">Animate working bots</T>
                    {reducedMotion && <T kind="sub">Your device keeps motion off.</T>}
                </View>
                <SettingSwitch accessibilityLabel="Animate working bots" disabled={saving || reducedMotion}
                    value={!reducedMotion && reading.avatarMotion}
                    onValueChange={avatarMotion => changeReading({ ...reading, avatarMotion })} />
            </View>
            <View style={[s.panel, { backgroundColor: c.panel }]}>
                <View style={s.row}>
                    <Face size={editor.swatch} working={playing && !!cycle} pose="Thinking" />
                    <View style={s.fill}><T kind="sub">Sample reply</T></View>
                    {!!cycle && <Button title={playing ? 'Stop preview' : 'Preview motion'}
                        style={{ maxWidth: '50%' }} press={() => play(!playing)} />}
                </View>
                <View style={!c.document && {
                    backgroundColor: c.card, padding: editor.inset, borderRadius: s.button.borderRadius,
                }}>
                    <Reply text="This is how a message will look in your chats." />
                </View>
            </View>
        </View>
    )
}

export default function AppearancePanel(settings: Settings) {
    const {
        catalog, appearance, saved, choose, save, saving, current, appearanceError, refresh, loading,
        unavailable, local, account, resetLocal, retryAccount, discard, themeChanged, readingChanged,
        forAccount, canSave, readError,
    } = settings
    const c = useTheme()
    const [expanded, expand] = useState(false)
    const [advanced, showAdvanced] = useState(false)
    const [previous, remember] = useState<Appearance>()
    const opener = useRef<React.ComponentRef<typeof View>>(null)
    const { panel } = useSettings()
    const loaded = !!saved
    useEffect(() => {
        if (panel === 'appearance' && loaded) focusControl(opener.current)
    }, [panel, loaded])
    const advancedButton = useRef<React.ComponentRef<typeof View>>(null)
    const wasSaving = useRef(false)
    const returnToChooser = useRef(false)
    const busy = saving || !saved
    const dirty = themeChanged || readingChanged
    const extension = current?.source !== undefined
    const mode = appearance.mode === 'black' ? 'black' : c.light ? 'light' : 'dark'
    const prior = previous && previous.themeId !== appearance.themeId
        ? catalog.find(item => item.id === previous.themeId) : undefined
    const back = prior && previous ? 'Back to ' + prior.name : undefined
    const discardReturns = back && saved && previous && sameTheme(saved, previous) && !readingChanged
    const wrap = [s.row, { flexWrap: 'wrap' as const, gap: editor.gap }]
    const title = expanded ? 'Hide themes' : 'Choose theme'

    useLayoutEffect(() => {
        if (returnToChooser.current && !expanded) {
            returnToChooser.current = false
            focusControl(opener.current)
        }
        if (wasSaving.current && !saving && !dirty) {
            focusControl(advanced ? advancedButton.current : opener.current)
        }
        wasSaving.current = saving
    }, [saving, dirty, advanced, expanded, appearance])

    function closeThemes() {
        returnToChooser.current = true
        expand(false)
    }
    function restore() {
        discard()
        remember(undefined)
        closeThemes()
    }
    return (
        <View testID="appearance" style={{ gap: editor.space, paddingVertical: editor.inset }}>
            <T kind="chatName">Appearance</T>
            {!saved ? <Pending>Loading appearance…</Pending> : <>
                {(!account || readError) && (
                    <Problem text={!account ? 'Couldn’t read your account theme. You can still save a local extension theme.'
                        : 'Couldn’t read all appearance settings on this device. Try loading them again.'}
                        retry={dirty || saving ? undefined : retryAccount} />
                )}
                <Options title="Mode" items={[...modes]} selected={appearance.mode}
                    disabled={busy} pick={item => choose({ ...appearance, mode: item.id })} />
                <View style={s.group} onKeyDown={event => {
                    if (expanded && event.nativeEvent.key === 'Escape') {
                        event.preventDefault()
                        closeThemes()
                    }
                }}>
                    <View style={wrap}>
                        <View style={{ flexGrow: 1, flexBasis: editor.preview }} accessibilityLiveRegion="polite">
                            <T kind="name">Theme</T>
                            {!expanded && <T>{current?.name || 'Daybreak'}</T>}
                            {extension && !themeChanged && local && <T kind="sub">Saved on this device</T>}
                        </View>
                        <Button ref={opener} title={title} expanded={expanded}
                            style={{ backgroundColor: c.card, maxWidth: '100%' }}
                            disabled={busy} press={() => {
                                if (!expanded) void refresh()
                                expand(!expanded)
                            }} />
                    </View>
                    {!current && !loading && !unavailable && !!catalog.length && (
                        <T kind="sub">This theme isn’t available here. You’re seeing Daybreak.</T>
                    )}
                    {expanded ? (
                        <ThemeChoices items={loading ? catalog.filter(t => t.source === undefined) : catalog}
                            selected={current?.id} mode={mode} accent={appearance.accent} disabled={busy}
                            pick={item => {
                                if (item.id !== appearance.themeId) remember(appearance)
                                choose(previewTheme(appearance, item))
                                closeThemes()
                            }} />
                    ) : (
                        <View style={s.row}>
                            <ThemeMiniature colors={c} />
                            <View style={[s.fill, { gap: editor.small }]}>
                                {!!current?.intent && <T kind="sub">{current.intent}</T>}
                                {!!current?.source && <T kind="sub">{current.source}</T>}
                            </View>
                        </View>
                    )}
                    {unavailable ? <Problem text="Couldn’t load extension themes. You can still use a built-in theme."
                        retry={() => refresh()} />
                        : expanded && (loading ? <Pending>Loading themes…</Pending>
                            : !catalog.some(t => t.source !== undefined) && <T kind="sub">No extension themes available.</T>)}
                    {back && previous && !discardReturns && (
                        <Button title={back} disabled={busy} style={{ alignSelf: 'flex-start', maxWidth: '100%' }}
                            press={() => {
                                choose(previous)
                                remember(undefined)
                                closeThemes()
                            }}>
                            <View style={{ maxWidth: '100%' }}><T color={c.intent}>{back}</T></View>
                        </Button>
                    )}
                </View>
                {current && current.variants.length > 1 && (
                    <Options title="Accent" items={current.variants.map(v => ({
                        id: v.id, name: v.name, swatch: v[mode].intent,
                    }))} selected={current.variants.find(v => v.id === appearance.accent)?.id ?? current.variants[0].id}
                        disabled={busy} pick={item => choose({ ...appearance, accent: item.id })} />
                )}
                {settings.reading && c.type && c.motion && <>
                    <Button ref={advancedButton} title="Text and motion" expanded={advanced} press={() => showAdvanced(!advanced)}
                        style={[s.row, { backgroundColor: c.panel }]}>
                        <View style={s.fill}><T kind="name">Text and motion</T></View>
                        <T color={c.intent}>{advanced ? 'Hide' : 'Show'}</T>
                    </Button>
                    {advanced && <ReadingPreview {...settings} />}
                </>}
                {!!appearanceError && <Problem text={appearanceError} />}
                {local && account && !expanded && !themeChanged && (
                    <Button title="Use account theme" disabled={busy} press={resetLocal} />
                )}
                {dirty && <>
                    <View accessibilityLiveRegion="polite">
                        <T kind="sub">{themeChanged && !current ? 'Choose an available theme to save this preview.'
                            : forAccount ? (readingChanged
                                ? 'Save the theme across spaces. Text and motion stay on this device in this space.'
                                : 'Saving updates your account across spaces.')
                            : Platform.OS === 'web' ? 'Save for this space in this browser tab.'
                            : 'Save for this space on this device.'}</T>
                    </View>
                    <View style={wrap}>
                        <Button title="Discard" disabled={busy} press={restore} style={{ maxWidth: '100%' }}>
                            {discardReturns ? <View style={{ maxWidth: '100%' }}>
                                <T center>Discard</T>
                                <T center kind="sub">{back}</T>
                            </View> : null}
                        </Button>
                        <Button title={saving ? 'Saving…' : forAccount ? 'Save for account' : 'Save on this device'}
                            primary disabled={!canSave} style={{ maxWidth: '100%' }} press={save} />
                    </View>
                </>}
            </>}
        </View>
    )
}
