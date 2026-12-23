// Resolve a checked theme file into the shared Colors the renderer reads. Faces never fetch:
// Literata and Atkinson fall back to the interface stack, and machine text uses a platform mono.

import {
    accentHues,
    apart,
    blackColors,
    contrast,
    hueOf,
    mix,
    paintAccent,
    withAlpha,
    type AccentId,
} from './themeColor.ts'
import { colorsOf, legible, type FaceId, type ThemeFile } from './themeFile.ts'
import type {
    Appearance,
    Choice,
    Colors,
    DensityTokens,
    LookOptions,
    MotionTokens,
    ShapeTokens,
    TypeFace,
    TypeTokens,
    Variant,
} from './themeTypes.ts'

const spaceBase = [4, 8, 12, 16, 24, 32, 48]
const curve = [0.2, 0.8, 0.2, 1] as const
const accents: { id: AccentId; name: string }[] = [
    { id: 'orange', name: 'Orange' },
    { id: 'green', name: 'Green' },
    { id: 'blue', name: 'Blue' },
]

const weightOf = (value: 400 | 500 | 600 | 700): TypeFace['fontWeight'] =>
    value === 400 ? '400' : value === 500 ? '500' : value === 600 ? '600' : '700'

/** Bundled faces the format names, mapped to stacks that never load a file or a URL. */
export function fontFamily(face: FaceId, role: 'interface' | 'machine' | 'reading'): string {
    if (role === 'machine' || face === 'jetbrains-mono') return 'JetBrains Mono, Menlo, monospace'
    return 'Inter, system-ui, sans-serif'
}

function faceStep(
    family: string,
    size: number,
    leading: number,
    weight: TypeFace['fontWeight'],
    tracking: number,
    readingScale: number,
): TypeFace {
    const fontSize = Math.max(11, Math.round(size * readingScale * 100) / 100)
    return {
        fontFamily: family,
        fontSize,
        lineHeight: Math.round(fontSize * leading),
        fontWeight: weight,
        letterSpacing: Math.round(tracking * fontSize * 100) / 100,
    }
}

export function resolveType(theme: ThemeFile, readingScale = 1): TypeTokens {
    const scale = theme.type.scale
    const interfaceFamily = fontFamily(theme.type.interface, 'interface')
    const machineFamily = fontFamily(theme.type.machine, 'machine')
    const readingFace = theme.type.reading ?? theme.type.interface
    const readingFamily = fontFamily(readingFace, 'reading')
    const headingFamily = theme.type.headings === 'machine' ? machineFamily : interfaceFamily
    const body = weightOf(theme.type.weights.body)
    const label = weightOf(theme.type.weights.label)
    const heading = weightOf(theme.type.weights.heading)
    const text = theme.type.leading.text
    const head = theme.type.leading.heading
    const track = theme.type.tracking
    const headTrack = theme.type.headingTracking
    const step = (family: string, size: number, leading: number, weight: TypeFace['fontWeight'], tracking: number) =>
        faceStep(family, size, leading, weight, tracking, readingScale)
    return {
        title: step(headingFamily, scale[5]!, head, heading, headTrack),
        chatName: step(headingFamily, scale[4]!, head, heading, headTrack),
        heading: step(headingFamily, scale[4]!, head, heading, headTrack),
        name: step(interfaceFamily, scale[3]!, text, label, track),
        body: step(interfaceFamily, scale[2]!, text, body, track),
        reading: step(readingFamily, scale[2]!, text, body, track),
        sub: step(interfaceFamily, scale[1]!, text, body, track),
        caption: step(interfaceFamily, scale[0]!, text, body, track),
        mono: step(machineFamily, scale[1]!, text, body, track),
        numerals: step(theme.type.machineNumerals ? machineFamily : interfaceFamily, scale[1]!, text, body, track),
        measure: theme.type.measure,
        measureWidth: Math.round(theme.type.measure * scale[2]! * 0.5 * readingScale),
        interfaceFamily,
        machineFamily,
        readingFamily,
        machineNumerals: theme.type.machineNumerals,
    }
}

export function resolveMotion(theme: ThemeFile, options: LookOptions = {}): MotionTokens {
    const reduced = options.reducedMotion === true
    const stillAvatar = reduced || options.avatarMotion === false
    const scale = theme.motion.scale
    const duration = (base: number) => (reduced ? 0 : Math.round(base * scale))
    return {
        reduced,
        animate: !reduced,
        live: reduced ? 'fade' : theme.motion.live,
        bloom: theme.motion.bloom,
        breath: stillAvatar ? 0 : theme.motion.breath,
        travel: stillAvatar ? 0 : theme.motion.travel,
        travelLine: theme.motion.travelLine,
        fast: duration(120),
        base: duration(220),
        slow: duration(420),
        curve,
    }
}

export function resolveDensity(theme: ThemeFile): DensityTokens {
    return {
        spacing: theme.density.spacing,
        space: spaceBase.map((step) => Math.max(2, Math.round(step * theme.density.spacing))),
        control: theme.density.control,
        row: theme.density.row,
        composerLines: theme.density.composerLines,
        pointer: theme.density.control.pointer,
        touch: theme.density.control.touch,
    }
}

export function resolveShape(theme: ThemeFile): ShapeTokens {
    return {
        corners: theme.shape.corners,
        cut: theme.shape.cut,
        registration: theme.shape.registration,
        radius: theme.shape.radius,
        line: theme.shape.line,
        iconStroke: theme.shape.iconStroke,
    }
}

function edgeOf(colors: Record<string, string>): string {
    let edge = colors['text-3']!
    for (let share = 1; share >= 0; share -= 0.05) {
        const candidate = mix(colors['text-3']!, colors['bg-1']!, share)
        if (contrast(candidate, colors['bg-0']!) >= 3 && contrast(candidate, colors['bg-1']!) >= 3) edge = candidate
        else break
    }
    return edge
}

// Resolve opaque fills once. Avatar pigments are checked against visors only.
// A space theme can have almost no contrast headroom, even for a very faint tint.
function characterColors(source: Record<string, string>, step: number) {
    const accent = source[`hue-${step}`]!
    const inks = [accent, source.text!, source['text-2']!, source['text-3']!, source.ember!,
        source.ion!, source.violet!, source.ok!, source.warn!, source.danger!]
    function tint(base: string, share: number) {
        const fill = mix(accent, base, share)
        return inks.every(ink => contrast(ink, fill) >= 4.5) ? fill : base
    }
    return { surface: tint(source['bg-1']!, 0.045), action: tint(source['bg-2']!, 0.1), accent }
}

function paintMode(theme: ThemeFile, light: boolean, black: boolean, options: LookOptions): Colors {
    const source = colorsOf(theme, light, black)
    const quiet = theme.id === 'front-office'
    const document = theme.surfaces.conversation === 'document'
    const panel = source['bg-1']!
    const card = source['bg-2']!
    const intent = source.ember!
    const characters = Array.from({ length: 12 }, (_, step) => characterColors(source, step))
    return {
        quiet,
        document,
        characters,
        light,
        base: source['bg-0']!,
        panel,
        card,
        over: source['bg-3']!,
        line: source.line!,
        ink: source.text!,
        sub: source['text-2']!,
        caption: source['text-3']!,
        intent,
        on: source['on-accent']!,
        live: source.ion!,
        delegation: source.violet!,
        warning: source.warn!,
        success: source.ok!,
        error: source.danger!,
        mine: quiet ? mix(source['bg-3']!, card, 0.7) : document ? card : mix(intent, panel, 0.3),
        edge: edgeOf(source),
        type: resolveType(theme, options.readingScale),
        motion: resolveMotion(theme, options),
        density: resolveDensity(theme),
        shape: resolveShape(theme),
        surfaces: {
            levels: theme.surfaces.levels,
            yard: {
                ...theme.surfaces.yard,
                color: withAlpha(source.line!, theme.surfaces.yard.strength),
            },
            conversation: theme.surfaces.conversation,
            scrim: withAlpha(source['bg-0']!, 0.72),
        },
        charactersDraw: theme.characters,
    }
}

function hueApart(color: string, hue: number): number {
    const distance = Math.abs(hueOf(color) - hue)
    return Math.min(distance, 360 - distance)
}

function withAccent(theme: ThemeFile, accent: AccentId): ThemeFile | null {
    const hue = accentHues[accent]
    if (hueApart(theme.light.color.ember, hue) < 20 || hueApart(theme.dark.color.ember, hue) < 20) return null
    const darkSurfaces = [
        theme.dark.color['bg-0'],
        theme.dark.color['bg-1'],
        theme.dark.color['bg-2'],
        theme.dark.color['bg-3'],
        '#000000',
        theme.dark.color['bg-0'],
        theme.dark.color['bg-1'],
        theme.dark.color['bg-2'],
    ]
    const lightSurfaces = [
        theme.light.color['bg-0'],
        theme.light.color['bg-1'],
        theme.light.color['bg-2'],
        theme.light.color['bg-3'],
    ]
    const dark = paintAccent(theme.dark.color.ember, theme.dark.color['on-accent'], hue, darkSurfaces, false)
    const light = paintAccent(theme.light.color.ember, theme.light.color['on-accent'], hue, lightSurfaces, true)
    if (!dark || !light) return null
    if (apart(dark.ember, theme.dark.color.ion) < 45 || apart(dark.ember, theme.dark.color.violet) < 45) return null
    if (apart(light.ember, theme.light.color.ion) < 45 || apart(light.ember, theme.light.color.violet) < 45) return null
    if (apart(theme.dark.color.ember, dark.ember) < 20 || apart(theme.light.color.ember, light.ember) < 20) return null
    const next: ThemeFile = {
        ...theme,
        dark: { ...theme.dark, color: { ...theme.dark.color, ember: dark.ember, 'on-accent': dark.onAccent } },
        light: { ...theme.light, color: { ...theme.light.color, ember: light.ember, 'on-accent': light.onAccent } },
    }
    return legible(next) ? next : null
}

function variantOf(theme: ThemeFile, id: string, name: string, options: LookOptions): Variant {
    return {
        id,
        name,
        light: paintMode(theme, true, false, options),
        dark: paintMode(theme, false, false, options),
        black: paintMode(theme, false, true, options),
    }
}

/** A Choice the Appearance list can show. Accents that fail a gate are left off. */
export function choiceFromTheme(theme: ThemeFile, source?: string, options: LookOptions = {}): Choice {
    const variants = [variantOf(theme, 'theme', 'Theme color', options)]
    for (const accent of accents) {
        const painted = withAccent(theme, accent.id)
        if (painted) variants.push(variantOf(painted, accent.id, accent.name, options))
    }
    return {
        id: theme.id,
        name: theme.name,
        intent: theme.intent,
        group: theme.group,
        ...(source !== undefined ? { source } : {}),
        variants,
    }
}

function reducedPreferred(options: LookOptions): boolean {
    if (options.reducedMotion !== undefined) return options.reducedMotion
    try {
        const media = (globalThis as { matchMedia?: (query: string) => { matches: boolean } }).matchMedia
        return media?.('(prefers-reduced-motion: reduce)')?.matches === true
    } catch {
        return false
    }
}

function readingScaleOf(value: number | undefined): number {
    return typeof value === 'number' && Number.isFinite(value) && value > 0 ? Math.min(2, Math.max(0.85, value)) : 1
}

/**
 * Colors for the current Appearance. Unknown themes fall back to Daybreak in the catalog, then to
 * the first catalog entry. Missing accents fall back to the theme's own color.
 */
export function resolvePalette(
    value: Appearance,
    catalog: Choice[],
    systemLight: boolean,
    fallback: Choice,
    options: LookOptions = {},
): Colors {
    const mode = value.mode === 'system' ? (systemLight ? 'light' : 'dark') : value.mode
    const choice = catalog.find((item) => item.id === value.themeId) ?? catalog.find((item) => item.id === fallback.id) ?? fallback
    const variant = choice.variants.find((item) => item.id === value.accent) ?? choice.variants[0] ?? fallback.variants[0]!
    const colors = variant[mode] ?? variant.dark
    const look = {
        reducedMotion: reducedPreferred(options),
        readingScale: readingScaleOf(options.readingScale),
        avatarMotion: options.avatarMotion,
    }
    if (!colors.type || !colors.motion) return colors
    if (look.readingScale === 1 && look.reducedMotion === colors.motion.reduced && look.avatarMotion !== false) return colors
    return {
        ...colors,
        type: scaleType(colors.type, look.readingScale),
        motion: restyleMotion(colors.motion, look),
    }
}

function scaleType(type: TypeTokens, readingScale: number): TypeTokens {
    if (readingScale === 1) return type
    const scale = (face: TypeFace): TypeFace => ({
        ...face,
        fontSize: Math.max(11, Math.round(face.fontSize * readingScale * 100) / 100),
        lineHeight: Math.round(Math.max(11, face.fontSize * readingScale) * (face.lineHeight / face.fontSize)),
        letterSpacing: Math.round(face.letterSpacing * readingScale * 100) / 100,
    })
    return {
        ...type,
        title: scale(type.title),
        chatName: scale(type.chatName),
        heading: scale(type.heading),
        name: scale(type.name),
        body: scale(type.body),
        reading: scale(type.reading),
        sub: scale(type.sub),
        caption: scale(type.caption),
        mono: scale(type.mono),
        numerals: scale(type.numerals),
        measureWidth: Math.round(type.measureWidth * readingScale),
    }
}

function restyleMotion(motion: MotionTokens, look: LookOptions): MotionTokens {
    const reduced = look.reducedMotion === true
    const stillAvatar = reduced || look.avatarMotion === false
    if (!reduced && !stillAvatar) return motion
    return {
        ...motion,
        reduced,
        animate: !reduced,
        live: reduced ? 'fade' : motion.live,
        breath: stillAvatar ? 0 : motion.breath,
        travel: stillAvatar ? 0 : motion.travel,
        fast: reduced ? 0 : motion.fast,
        base: reduced ? 0 : motion.base,
        slow: reduced ? 0 : motion.slow,
    }
}

export { blackColors }
