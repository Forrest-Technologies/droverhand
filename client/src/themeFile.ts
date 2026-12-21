// An extension's theme file is untrusted data. This checks it on the device against the closed v1
// format and gates of docs/architecture/09-design-direction.md. Only validated files are resolved.

import { utf8ByteLength } from './botTransfer.ts'
import { apart, blackColors, contrast, mix } from './themeColor.ts'

type Check<T> = (value: unknown) => value is T
type Checked<C> = C extends Check<infer T> ? T : never

export const isRecord = (value: unknown): value is Record<string, unknown> =>
    typeof value === 'object' && value !== null && !Array.isArray(value)
const number =
    (min: number, max: number) =>
    (value: unknown): value is number =>
        typeof value === 'number' && Number.isFinite(value) && value >= min && value <= max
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

const themeShape = object({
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
        control: object({ pointer: whole(32, 48), touch: whole(44, 56) }),
        row: object({ pointer: whole(32, 56), touch: whole(44, 64) }),
        composerLines: whole(4, 12),
    }),
    shape: object({
        corners: oneOf('faceted', 'square', 'ticked', 'rounded'),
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

export type ThemeFile = Checked<typeof themeShape>
export type FaceId = ThemeFile['type']['interface']

const corners = {
    faceted: [
        [4, 10],
        [8, 16],
        [0, 16],
        [0, 16],
        [0, 16],
    ],
    square: [
        [0, 0],
        [0, 0],
        [2, 8],
        [2, 12],
        [4, 16],
    ],
    ticked: [
        [4, 10],
        [8, 16],
        [0, 0],
        [0, 0],
        [0, 0],
    ],
    rounded: [
        [0, 0],
        [0, 0],
        [8, 22],
        [12, 24],
        [16, 28],
    ],
} as const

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

const pairs: [string[], string[], number][] = [
    [[...readable, ...hues], surfaces, 4.5],
    [['on-accent'], ['ember'], 4.5],
    [visors, heads, 3],
]

export function colorsOf(theme: ThemeFile, light: boolean, black = false): Record<string, string> {
    if (light) return theme.light.color
    return black ? blackColors(theme.dark.color) : theme.dark.color
}

export function legible({ dark, light, surfaces: ground }: ThemeFile): boolean {
    const night = dark.color
    const black = blackColors(night)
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

const blocked = /https?:|data:|file:|javascript:|url\(|[<>\\/]/i

function trusted(value: unknown): boolean {
    if (typeof value === 'string') return !blocked.test(value)
    if (Array.isArray(value)) return value.every(trusted)
    if (isRecord(value)) return Object.values(value).every(trusted)
    return true
}

/** True when any object in the JSON text repeats a key, or nesting exceeds 16. Size is checked by the caller. */
export function duplicateKey(text: string): boolean {
    let at = 0
    const skip = () => {
        while (at < text.length && (text[at] === ' ' || text[at] === '\n' || text[at] === '\r' || text[at] === '\t')) at++
    }
    const readString = () => {
        if (text[at] !== '"') return null
        at++
        let out = ''
        while (at < text.length) {
            const ch = text[at++]!
            if (ch === '"') return out
            if (ch === '\\') {
                const next = text[at++]
                if (next === undefined) return null
                out += next === 'u' ? text.slice(at, (at += 4)) : next
            } else out += ch
        }
        return null
    }
    const readValue = (depth: number): boolean => {
        if (depth > 16) return true
        skip()
        const ch = text[at]
        if (ch === '{') {
            at++
            skip()
            const keys = new Set<string>()
            if (text[at] === '}') {
                at++
                return false
            }
            while (at < text.length) {
                skip()
                const key = readString()
                if (key === null) return true
                if (keys.has(key)) return true
                keys.add(key)
                skip()
                if (text[at] !== ':') return true
                at++
                if (readValue(depth + 1)) return true
                skip()
                if (text[at] === ',') {
                    at++
                    continue
                }
                if (text[at] === '}') {
                    at++
                    return false
                }
                return true
            }
            return true
        }
        if (ch === '[') {
            at++
            skip()
            if (text[at] === ']') {
                at++
                return false
            }
            while (at < text.length) {
                if (readValue(depth + 1)) return true
                skip()
                if (text[at] === ',') {
                    at++
                    continue
                }
                if (text[at] === ']') {
                    at++
                    return false
                }
                return true
            }
            return true
        }
        if (ch === '"') return readString() === null
        while (at < text.length && !',]} \n\r\t'.includes(text[at]!)) at++
        return false
    }
    try {
        return readValue(1)
    } catch {
        return true
    }
}

export function readThemeFile(file: string): ThemeFile | null {
    if (utf8ByteLength(file) > 32 * 1024) return null
    try {
        if (duplicateKey(file)) return null
    } catch {
        return null
    }
    let value: unknown
    try {
        value = JSON.parse(file)
    } catch {
        return null
    }
    if (!trusted(value) || !themeShape(value) || !coherent(value) || !legible(value)) return null
    return value
}

export function themeFileOf(value: unknown): ThemeFile | null {
    try {
        return readThemeFile(JSON.stringify(value))
    } catch {
        return null
    }
}
