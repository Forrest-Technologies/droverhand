import type { Desktop } from './desktop'
import day from '../assets/daybreak.json'
import { createContext, useContext } from 'react'
import { builtinTheme, builtinThemes } from './palette'
import { choiceFromTheme, resolvePalette } from './themeTokens'
import type { Appearance, Choice, Colors, LookOptions } from './themeTypes'

export type {
    Appearance,
    CharacterTokens,
    Choice,
    Colors,
    DensityTokens,
    LookOptions,
    Mode,
    MotionTokens,
    ShapeTokens,
    SurfaceTokens,
    TypeFace,
    TypeTokens,
    Variant,
} from './themeTypes'
export const initial: Appearance = {
    themeId: 'daybreak',
    mode: 'system',
    accent: 'theme',
    liveness: 'trail-ticker',
}

const fallback = choiceFromTheme(builtinTheme())

/**
 * Colors, type and motion for the current appearance. `options` is device-only: reduced motion,
 * a local reading-size multiplier, and whether a working avatar may move. This function does not
 * read storage.
 */
export function palette(
    value: Appearance,
    catalog: Choice[],
    systemLight: boolean,
    options?: LookOptions,
): Colors {
    return resolvePalette(value, catalog.length ? catalog : builtinThemes(), systemLight, fallback, options)
}

export const entryMarkSize = 64
export const previewImageHeight = 690
// Isolated HTML has its own default ink and cannot inherit the surrounding app theme.
export const documentSurface = { backgroundColor: day.light.color['bg-1'], height: '65dvh' }

export const Theme = createContext<Colors & { desktop?: Desktop }>(palette(initial, [], false))
export const useTheme = () => useContext(Theme)

export const cardLayout = {
    pressedScale: 0.98,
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
    visor: '#111e38',
    bevel: '#304464',
    shine: '#ffffff',
    leaf: '#52dbaa',
    vein: '#128675',
}
export const editor = {
    maxWidth: 1040,
    split: 576,
    navigation: 344,
    railRatio: 0.43,
    hairline: 1,
    small: 4,
    gap: 8,
    inset: 12,
    space: 16,
    icon: 20,
    compact: 16,
    profile: 56,
    preview: 116,
    largePreview: 176,
    stage: 224,
    option: 52,
    swatch: 32,
    eyeSample: 64,
    target: 44,
    familyWidth: 68,
    tabWidth: 88,
    line: 2,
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
