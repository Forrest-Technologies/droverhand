// An extension's theme file is untrusted data. This checks it on the device against the closed v1
// format and gates of docs/architecture/09-design-direction.md. Only validated files become choices.

import { utf8ByteLength } from './botTransfer.ts'
import { builtinThemes, surfaces as paletteSurfaces } from './palette.ts'
import type { SpaceThemeFile } from './view.ts'

type Check<T> = (value: unknown) => value is T
type Checked<C> = C extends Check<infer T> ? T : never

const isRecord = (value: unknown): value is Record<string, unknown> =>
    typeof value === 'object' && value !== null && !Array.isArray(value)
const number =
    (min: number, max: number) =>
    (value: unknown): value is number =>
        typeof value === 'number' && value >= min && value <= max
const whole =
    (min: number, max: number) =>
    (value: unknown): value is number =>
        Number.isInteger(value) && number(min, max)(value)
const oneOf =
    <const T>(...options: T[]) =>
    (value: unknown): value is T =>
        (options as unknown[]).includes(value)
const matching =
    (pattern: RegExp, max: number) =>
    (value: unknown): value is string =>
        typeof value === 'string' && value.length <= max && value.trim() !== '' && pattern.test(value)
const list =
    <T>(item: Check<T>) =>
    (value: unknown): value is T[] =>
        Array.isArray(value) && value.every(item)
/** Exactly these keys: a missing one and an unknown one both fail. */
const object =
    <S extends Record<string, Check<unknown>>>(shape: S) =>
    (value: unknown): value is { [K in keyof S]: Checked<S[K]> } =>
        isRecord(value) &&
        Object.keys(value).length === Object.keys(shape).length &&
        Object.entries(shape).every(([key, check]) => Object.hasOwn(value, key) && check(value[key]))

const plain = /^[^\u0000-\u001f\u007f-\u009f]+$/
const idWords = /^[a-z]+(-[a-z]+)*$/
const flag = oneOf(true, false)
const face = oneOf('inter', 'jetbrains-mono', 'literata', 'atkinson-hyperlegible-next')
const weight = oneOf(400, 500, 600, 700)

const twelve = (name: string) => Array.from({ length: 12 }, (_, step) => `${name}-${step}`)
const surfaces = ['bg-0', 'bg-1', 'bg-2', 'bg-3']
const hues = twelve('hue')
const heads = twelve('head')
const visors = ['visor', 'visor-lit', 'visor-failed']
const readable = ['text', 'text-2', 'text-3', 'ember', 'ion', 'violet', 'ok', 'warn', 'danger']
const colorNames = [...surfaces, 'line', ...readable, 'on-accent', ...hues, ...heads, 'on-head', ...visors]

const hex = matching(/^#[0-9a-f]{6}$/i, 7)
const mode = object({
    hues: object({ lightness: number(0, 1), chroma: number(0, 0.4) }),
    color: object(Object.fromEntries(colorNames.map((name) => [name, hex]))),
})

const themeFile = object({
    format: oneOf(1),
    id: matching(idWords, 40),
    name: matching(plain, 40),
    intent: matching(plain, 120),
    group: oneOf('expressive', 'professional'),
    firstMode: oneOf('dark', 'light'),
    suits: list(oneOf('large-text', 'reduced-motion')),
    type: object({
        interface: face,
        machine: face,
        reading: (value: unknown) => value === null || face(value),
        headings: oneOf('interface', 'machine'),
        machineNumerals: flag,
        scale: list(whole(11, Number.MAX_SAFE_INTEGER)),
        weights: object({ body: weight, label: weight, heading: weight }),
        leading: object({ text: number(1.3, 1.7), heading: number(1.1, 1.4) }),
        tracking: number(-0.02, 0.04),
        headingTracking: number(-0.02, 0.04),
        measure: whole(55, 80),
    }),
    density: object({
        spacing: number(0.85, 1.25),
        // The lower bounds are the 32 px pointer and 44 px touch targets.
        control: object({ pointer: whole(32, 48), touch: whole(44, 56) }),
        row: object({ pointer: whole(32, 56), touch: whole(44, 64) }),
        composerLines: whole(4, 12),
    }),
    shape: object({
        corners: oneOf('faceted', 'square', 'ticked', 'rounded'),
        // The ranges of cuts and radii depend on the corners: see `corners` below.
        cut: object({ control: whole(0, 10), frame: whole(0, 16) }),
        registration: flag,
        radius: object({ control: whole(0, 22), card: whole(0, 24), sheet: whole(0, 28) }),
        line: whole(1, 2),
        iconStroke: number(1.5, 2),
    }),
    surfaces: object({
        levels: whole(2, 3),
        yard: object({ texture: oneOf('dots', 'lines', 'grid', 'none'), strength: number(0, 0.7), step: whole(12, 32) }),
        conversation: oneOf('document', 'bubbles'),
    }),
    motion: object({
        scale: number(0.8, 1.3),
        bloom: whole(0, 8),
        breath: whole(2080, 3380),
        travel: whole(1040, 1690),
        live: oneOf('loop', 'fade'),
        travelLine: whole(2, 3),
    }),
    characters: object({
        head: object({ lightness: number(0.4, 0.6), chroma: number(0.04, 0.12) }),
        facet: number(0, 0.15),
        line: number(2, 3.5),
        visor: oneOf('band', 'outlined'),
    }),
    dark: mode,
    light: mode,
})

export type ThemeFile = Checked<typeof themeFile>
export type SpaceTheme = SpaceThemeFile & { theme: ThemeFile }

/** What each corner language allows: control cut, frame cut, then control, card and sheet radius. */
const corners = {
    faceted: [[4, 10], [8, 16], [0, 16], [0, 16], [0, 16]],
    square: [[0, 0], [0, 0], [2, 8], [2, 12], [4, 16]],
    ticked: [[4, 10], [8, 16], [0, 0], [0, 0], [0, 0]],
    rounded: [[0, 0], [0, 0], [8, 22], [12, 24], [16, 28]],
} as const

/** The bounds that hold between two or more values. */
function coherent({ type, shape, surfaces: ground, motion, characters, suits }: ThemeFile): boolean {
    const { body, label, heading } = type.weights
    const sizes = [shape.cut.control, shape.cut.frame, shape.radius.control, shape.radius.card, shape.radius.sheet]
    return (
        new Set(suits).size === suits.length &&
        type.machine !== type.interface &&
        type.machine !== type.reading &&
        type.scale.length === 6 &&
        type.scale.every((size, step) => step === 0 || size > type.scale[step - 1]!) &&
        type.scale[2]! >= 13 &&
        type.scale[2]! <= 16 &&
        body < label &&
        label <= heading &&
        corners[shape.corners].every(([min, max], at) => number(min, max)(sizes[at])) &&
        (!shape.registration || shape.corners === 'ticked') &&
        (ground.yard.texture !== 'none' || ground.yard.strength === 0) &&
        (motion.bloom > 0 || characters.visor === 'outlined')
    )
}

type Triple = [number, number, number]
const times = (rows: Triple[], [x, y, z]: Triple) => rows.map(([a, b, c]) => a * x + b * y + c * z) as Triple

/** A #RRGGBB color as linear sRGB. */
const linear = (color: string) =>
    [1, 3, 5].map((start) => {
        const value = parseInt(color.slice(start, start + 2), 16) / 255
        return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
    }) as Triple

const oklab = (color: string) =>
    times(
        [
            [0.2104542553, 0.793617785, -0.0040720468],
            [1.9779984951, -2.428592205, 0.4505937099],
            [0.0259040371, 0.7827717662, -0.808675766],
        ],
        times(
            [
                [0.4122214708, 0.5363325363, 0.0514459929],
                [0.2119034982, 0.6806995451, 0.1073969566],
                [0.0883024619, 0.2817188376, 0.6299787005],
            ],
            linear(color),
        ).map(Math.cbrt) as Triple,
    )

/** `share` of the first color over the second, mixed in Oklab, as the #RRGGBB a screen draws. */
function mix(first: string, second: string, share: number): string {
    const other = oklab(second)
    const lab = oklab(first).map((value, at) => value * share + other[at]! * (1 - share)) as Triple
    const cones = times(
        [
            [1, 0.3963377774, 0.2158037573],
            [1, -0.1055613458, -0.0638541728],
            [1, -0.0894841775, -1.291485548],
        ],
        lab,
    ).map((value) => value ** 3) as Triple
    const channels = times(
        [
            [4.0767416621, -3.3077115913, 0.2309699292],
            [-1.2684380046, 2.6097574011, -0.3413193965],
            [-0.0041960863, -0.7034186147, 1.707614701],
        ],
        cones,
    ).map((value) => {
        const encoded = value <= 0.0031308 ? value * 12.92 : 1.055 * value ** (1 / 2.4) - 0.055
        return Math.round(Math.min(1, Math.max(0, encoded)) * 255)
            .toString(16)
            .padStart(2, '0')
    })
    return `#${channels.join('')}`
}

function contrast(first: string, second: string): number {
    const [a, b] = [first, second].map((color) => {
        const [r, g, bl] = linear(color)
        return 0.2126 * r + 0.7152 * g + 0.0722 * bl + 0.05
    }) as [number, number]
    return Math.max(a, b) / Math.min(a, b)
}

function apart(first: string, second: string): number {
    const [a, b] = [first, second].map((color) => {
        const [, x, y] = oklab(color)
        return (Math.atan2(y, x) * 180) / Math.PI
    }) as [number, number]
    const distance = Math.abs(a - b)
    return Math.min(distance, 360 - distance)
}

/**
 * Foregrounds, backgrounds, and the least contrast between them. The first row also covers the
 * 3:1 interface gate for `text-3` and `ember`.
 */
const pairs: [string[], string[], number][] = [
    [[...readable, ...hues], surfaces, 4.5],
    [['on-accent'], ['ember'], 4.5],
    [visors, heads, 3],
]

function legible({ dark, light, surfaces: ground }: ThemeFile): boolean {
    const night = dark.color
    // Black is not stored: it is the dark mode, each surface one level down, on black.
    const black = { ...night, 'bg-0': '#000000', 'bg-1': night['bg-0']!, 'bg-2': night['bg-1']!, 'bg-3': night['bg-2']! }
    return [night, light.color, black].every((colors: Record<string, string>) => {
        const meets = (foregrounds: string[], backgrounds: string[], least: number) =>
            foregrounds.every((f) => backgrounds.every((b) => contrast(colors[f]!, colors[b]!) >= least))
        const bubble = ground.conversation === 'bubbles' ? mix(colors.ember!, colors['bg-1']!, 0.3) : colors['bg-2']!
        return (
            pairs.every((pair) => meets(...pair)) &&
            contrast(colors.text!, bubble) >= 4.5 &&
            contrast(colors['text-2']!, bubble) >= 4.5 &&
            apart(colors.ember!, colors.ion!) >= 45 &&
            apart(colors.ember!, colors.violet!) >= 45 &&
            apart(colors.ion!, colors.violet!) >= 45
        )
    })
}

function readThemeFile(file: string): ThemeFile | null {
    if (utf8ByteLength(file) > 32 * 1024) return null
    let value: unknown
    try {
        value = JSON.parse(file)
    } catch {
        return null
    }
    return themeFile(value) && coherent(value) && legible(value) ? value : null
}

/** DroverHand's own theme ids, the server's list, and whatever else this client builds in. */
const reserved = [
    'front-office',
    'night-yard',
    'signal-room',
    'paper-ledger',
    'workbench',
    'blueprint',
    'quiet-hours',
    'foundry',
    'candy-circuit',
    'green-screen',
    ...builtinThemes().map((theme) => theme.id),
]

/**
 * The records of `spaceThemes` that are safe to offer, in the order given. Each bad record is left
 * out on its own; of two valid files with one id, the first is kept. The name is the file's own.
 */
export function readSpaceThemes(records: readonly SpaceThemeFile[]): SpaceTheme[] {
    const taken = new Set(reserved)
    return records.flatMap((record) => {
        if (!isRecord(record)) return []
        const { id, source, file } = record
        if (typeof id !== 'string' || typeof source !== 'string' || typeof file !== 'string') return []
        const theme = readThemeFile(file)
        if (!theme || theme.id !== id || taken.has(id)) return []
        taken.add(id)
        return [{ id, name: theme.name, source, file, theme }]
    })
}

/** Render the same three palettes and conversation tint that passed the gates above. */
export function extensionChoices(records: readonly SpaceThemeFile[]) {
    return readSpaceThemes(records).map(({ id, name, source, theme }) => {
        const document = theme.surfaces.conversation === 'document'
        function colors(light: boolean, black = false) {
            const tokens = paletteSurfaces(theme[light ? 'light' : 'dark'].color, light, black)
            const mine = document ? tokens.card : mix(tokens.intent, tokens.panel, 0.3)
            return { ...tokens, document, mine }
        }
        return {
            id, name, source, intent: theme.intent,
            variants: [{
                id: 'theme', name: 'Theme color',
                light: colors(true), dark: colors(false), black: colors(false, true),
            }],
        }
    })
}
