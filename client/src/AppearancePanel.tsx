import React, { useState } from 'react'
import { View } from 'react-native'
import { type Appearance, type Choice, useTheme } from './theme'
import { failure, type Request } from './client'
import { T, Button, Problem, s } from './ui'

export type StyleProps = {
    catalog: Choice[]
    appearance: Appearance
    saved?: Appearance
    choose: (value: Appearance) => void
    committed: (value: Appearance) => void
    appearanceError: string
}
export default function AppearancePanel({
    catalog,
    appearance,
    saved,
    choose,
    committed,
    appearanceError,
    request,
}: StyleProps & { request: Request }) {
    const c = useTheme()
    const [busy, setBusy] = useState(false),
        [error, setError] = useState(''),
        [expanded, expand] = useState(false)
    const current = catalog.find((t) => t.id === appearance.themeId)
    const dirty =
        saved &&
        (appearance.themeId !== saved.themeId ||
            appearance.mode !== saved.mode ||
            appearance.accent !== saved.accent)
    async function save() {
        if (busy || !dirty || !current) return
        setBusy(true)
        setError('')
        try {
            committed(await request<Appearance>('setAppearance', appearance))
        } catch (e) {
            setError(failure(e))
        } finally {
            setBusy(false)
        }
    }
    const wrap = [s.row, { flexWrap: 'wrap' as const, gap: 5 }]
    return (
        <>
            <T kind="name">Appearance</T>
            {!!appearanceError && <Problem text={appearanceError} />}
            {!current && !!catalog.length && (
                <T kind="sub">This theme isn’t available here. You’re seeing Daybreak.</T>
            )}
            <View style={wrap}>
                {(['system', 'light', 'dark', 'black'] as const).map((mode) => (
                    <Button
                        key={mode}
                        disabled={busy}
                        title={mode[0].toUpperCase() + mode.slice(1)}
                        active={appearance.mode === mode}
                        press={() => choose({ ...appearance, mode })}
                    />
                ))}
            </View>
            <View style={s.row}>
                <View style={s.fill}>
                    <T kind="name">Theme</T>
                    <T kind="sub">{current?.name || 'Daybreak'}</T>
                </View>
                <Button
                    title={expanded ? 'Hide themes' : 'Choose theme'}
                    press={() => expand(!expanded)}
                />
            </View>
            {expanded &&
                catalog.map((t) => {
                    const swatch = t.variants[0][c.light ? 'light' : 'dark']
                    return (
                        <Button
                            title={t.name}
                            key={t.id}
                            style={[s.row, { justifyContent: 'flex-start' }]}
                            active={current?.id === t.id}
                            disabled={busy}
                            press={() => {
                                choose({ ...appearance, themeId: t.id, accent: 'theme' })
                                expand(false)
                            }}
                        >
                            <View
                                style={[
                                    s.row,
                                    {
                                        backgroundColor: swatch.panel,
                                        padding: 6,
                                        gap: 4,
                                        borderRadius: 8,
                                    },
                                ]}
                            >
                                {[swatch.intent, swatch.live, swatch.ink].map((color, i) => (
                                    <View
                                        key={i}
                                        style={{
                                            width: 13,
                                            height: 13,
                                            borderRadius: 7,
                                            backgroundColor: color,
                                        }}
                                    />
                                ))}
                            </View>
                            <T>{t.name}</T>
                        </Button>
                    )
                })}
            {current && current.variants.length > 1 && (
                <>
                    <T kind="name">Accent</T>
                    <View style={wrap}>
                        {current.variants.map((v) => (
                            <Button
                                title={v.name}
                                key={v.id}
                                active={v.id === appearance.accent}
                                disabled={busy}
                                press={() => choose({ ...appearance, accent: v.id })}
                            />
                        ))}
                    </View>
                </>
            )}
            {dirty && (
                <>
                    <T kind="sub">Preview on this device. Saving updates your account across spaces.</T>
                    <View style={wrap}>
                        <Button title="Discard" disabled={busy} press={() => choose(saved)} />
                        <Button
                            title={busy ? 'Saving…' : 'Save for account'}
                            primary
                            disabled={busy || !current}
                            press={save}
                        />
                    </View>
                </>
            )}
            {!!error && <Problem text={error} />}
        </>
    )
}
