import type { Desktop, SettingsLayout } from './desktop'
import day from '../assets/daybreak.json'
import { createContext, useContext } from 'react'
import { builtinTheme, builtinThemes, defaultThemeId } from './palette'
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
    themeId: defaultThemeId,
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

export const entryMarkSize = 56
export const layout = {
    phone: 800, tabletRail: 238, target: 44, icon: 20, smallIcon: 16,
    header: 64, phoneHeader: 56, portrait: 36, identity: 32, mark: 26,
    line: 1, tiny: 2, small: 4, gap: 8, inset: 12, space: 16, section: 24, gutter: 28,
    control: 8, card: 12, bubble: 17, sheet: 20, composer: 22,
    body: 15, label: 14, caption: 13, chat: 16, heading: 17, title: 20,
    page: 864, workspace: 1080, split: 736, menu: 188, inspector: 560,
    entry: 440, row: 68, crewPortrait: 64, narrowPortrait: 48,
} as const
export const previewImageHeight = 690
// Isolated HTML has its own default ink and cannot inherit the surrounding app theme.
export const documentSurface = { backgroundColor: day.light.color['bg-1'], height: '65dvh' }

export const Theme = createContext<Colors & { desktop?: Desktop; settings?: SettingsLayout }>(palette(initial, [], false))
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
    recheck: 1000,
    slow: 4000,
    step: 120,
    curve: [0.2, 0.8, 0.2, 1] as const,
    swipe: 44,
    directionBias: 2,
    footerRoom: 400,
}

export const knowledgeLayout = {
    tree: 280, linksButton: 900, drawing: 560, menu: 280, textLines: 12, dot: 10, arrow: 4, link: 96, label: 160,
    smallest: 12, largest: 320, zoom: 1.4,
}

export const searchLayout = { field: 200 }

export const contextLayout = { ring: 20, share: 72 }

export const callLayout = {
    inset: 12, gap: 8, space: 16, small: 4, actionWidth: 76, actionInset: 6, actionPadding: 10,
    short: 500, compactFace: 88, face: 212,
}
