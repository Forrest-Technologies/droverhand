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
export const entryMarkSize = 64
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

// Stable identity pigments across modes. Text and selection use the active theme.
export const shell = {
    amber: { light: '#ffe796', mid: '#ffb342', deep: '#ed6b26' },
    coral: { light: '#ffd2ad', mid: '#ff8861', deep: '#d74645' },
    rose: { light: '#ffc4ed', mid: '#fa83c8', deep: '#c63c82' },
    iris: { light: '#e1cdff', mid: '#b394ff', deep: '#754bda' },
    sky: { light: '#b4f5ff', mid: '#56d8ff', deep: '#247cd8' },
    jade: { light: '#baffd9', mid: '#4dddb1', deep: '#098779' },
}
export const enamel = {
    visor: '#111e38', bevel: '#304464', shine: '#ffffff', leaf: '#52dbaa', vein: '#128675',
}
export const editor = {
    maxWidth: 1040, split: 576, navigation: 344, railRatio: 0.43,
    hairline: 1, small: 4, gap: 8, inset: 12, space: 16, icon: 20, compact: 16,
    profile: 56, preview: 116, largePreview: 176, stage: 224, option: 52, swatch: 32, eyeSample: 64, target: 44,
    familyWidth: 68, tabWidth: 88, line: 2,
}

export const feedback = {
    slow: 4000,
    step: 120,
    curve: [0.2, 0.8, 0.2, 1] as const,
    swipe: 44,
    directionBias: 2,
    footerRoom: 400,
}

export const callLayout = {
    inset: 12, gap: 8, space: 16, small: 4, actionWidth: 76, actionInset: 6, actionPadding: 10,
    short: 500, compactFace: 88, face: 212,
}
