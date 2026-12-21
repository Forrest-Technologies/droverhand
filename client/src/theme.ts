import day from '../assets/daybreak.json'
import { createContext, useContext } from 'react'
export type Colors = {
    document?: boolean
    characters?: { surface: string; action: string; accent: string }[]
    light: boolean
    base: string
    panel: string
    card: string
    over: string
    line: string
    ink: string
    sub: string
    intent: string
    on: string
    delegation?: string
    warning?: string
    success?: string
    live: string
    error: string
    mine: string
    edge: string
}
export type Mode = 'system' | 'dark' | 'light' | 'black'
export type Appearance = { themeId: string; mode: Mode; accent: string; liveness: string }
export type Variant = { id: string; name: string; light: Colors; dark: Colors; black: Colors }
export type Choice = { source?: string; intent?: string; id: string; name: string; variants: Variant[] }
export const initial: Appearance = {
    themeId: 'daybreak',
    mode: 'system',
    accent: 'theme',
    liveness: 'trail-ticker',
}
export function palette(value: Appearance, catalog: Choice[], systemLight: boolean): Colors {
    const mode = value.mode === 'system' ? (systemLight ? 'light' : 'dark') : value.mode
    const choice =
        catalog.find((t) => t.id === value.themeId) ?? catalog.find((t) => t.id === initial.themeId)
    const variant = choice?.variants.find((v) => v.id === value.accent) ?? choice?.variants[0]
    if (variant) return variant[mode] ?? variant.dark
    const light = mode === 'light',
        c = day[light ? 'light' : 'dark'].color
    return {
        light,
        base: c['bg-0'],
        panel: c['bg-1'],
        card: c['bg-2'],
        over: c['bg-3'],
        line: c.line,
        ink: c.text,
        sub: c['text-2'],
        intent: c.ember,
        on: c['on-accent'],
        live: c.ion,
        error: c.danger,
        mine: c['bg-3'],
        edge: c['text-2'],
    }
}
export const previewImageHeight = 690
// Isolated HTML has its own default ink and cannot inherit the surrounding app theme.
export const documentSurface = { backgroundColor: day.light.color['bg-1'], height: '65dvh' }

export const Theme = createContext<Colors>(palette(initial, [], false))
export const useTheme = () => useContext(Theme)

export const cardLayout = {
    space: 8,
    fieldWidth: 144,
    mark: 18,
    radius: 6,
    line: 1,
    focus: 2,
}
