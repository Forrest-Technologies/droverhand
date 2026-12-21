/** Color math shared by the theme reader and the token resolver. */

export type Triple = [number, number, number]

const times = (rows: Triple[], [x, y, z]: Triple) => rows.map(([a, b, c]) => a * x + b * y + c * z) as Triple

/** A #RRGGBB color as linear sRGB. */
export const linear = (color: string) =>
    [1, 3, 5].map((start) => {
        const value = parseInt(color.slice(start, start + 2), 16) / 255
        return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
    }) as Triple

export const oklab = (color: string) =>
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

const encode = (value: number) => {
    const encoded = value <= 0.0031308 ? value * 12.92 : 1.055 * value ** (1 / 2.4) - 0.055
    return Math.round(Math.min(1, Math.max(0, encoded)) * 255)
        .toString(16)
        .padStart(2, '0')
}

const fromOklab = (lab: Triple) => {
    const cones = times(
        [
            [1, 0.3963377774, 0.2158037573],
            [1, -0.1055613458, -0.0638541728],
            [1, -0.0894841775, -1.291485548],
        ],
        lab,
    ).map((value) => value ** 3) as Triple
    return times(
        [
            [4.0767416621, -3.3077115913, 0.2309699292],
            [-1.2684380046, 2.6097574011, -0.3413193965],
            [-0.0041960863, -0.7034186147, 1.707614701],
        ],
        cones,
    )
}

const hexOf = (channels: Triple) => `#${channels.map(encode).join('')}`

/** `share` of the first color over the second, mixed in Oklab, as the #RRGGBB a screen draws. */
export function mix(first: string, second: string, share: number): string {
    const other = oklab(second)
    const lab = oklab(first).map((value, at) => value * share + other[at]! * (1 - share)) as Triple
    return hexOf(fromOklab(lab))
}

export function contrast(first: string, second: string): number {
    const [a, b] = [first, second].map((color) => {
        const [r, g, bl] = linear(color)
        return 0.2126 * r + 0.7152 * g + 0.0722 * bl + 0.05
    }) as [number, number]
    return Math.max(a, b) / Math.min(a, b)
}

export function hueOf(color: string): number {
    const [, x, y] = oklab(color)
    return (Math.atan2(y, x) * 180) / Math.PI
}

export function apart(first: string, second: string): number {
    const distance = Math.abs(hueOf(first) - hueOf(second))
    return Math.min(distance, 360 - distance)
}

export function chromaOf(color: string): number {
    const [, a, b] = oklab(color)
    return Math.hypot(a, b)
}

export function lightnessOf(color: string): number {
    return oklab(color)[0]
}

const inGamut = (channels: Triple) => channels.every((value) => value >= -0.0001 && value <= 1.0001)

/** An Oklab hue at the given lightness and chroma, chroma lowered until a screen can show it. */
export function fromHue(lightness: number, chroma: number, hue: number): string {
    const radians = (hue * Math.PI) / 180
    let chromaNow = chroma
    for (let step = 0; step < 80; step++) {
        const lab: Triple = [lightness, chromaNow * Math.cos(radians), chromaNow * Math.sin(radians)]
        const channels = fromOklab(lab)
        if (inGamut(channels)) return hexOf(channels)
        chromaNow *= 0.95
        if (chromaNow < 0.002) return hexOf(fromOklab([lightness, 0, 0]))
    }
    return hexOf(fromOklab([lightness, 0, 0]))
}

export function withAlpha(color: string, alpha: number): string {
    const [r, g, b] = [1, 3, 5].map((start) => parseInt(color.slice(start, start + 2), 16))
    return `rgba(${r}, ${g}, ${b}, ${alpha})`
}

/** Black is the dark mode with bg-0 black and each surface taking the color of the one below. */
export function blackColors(dark: Record<string, string>): Record<string, string> {
    return {
        ...dark,
        'bg-0': '#000000',
        'bg-1': dark['bg-0']!,
        'bg-2': dark['bg-1']!,
        'bg-3': dark['bg-2']!,
    }
}

export const accentHues = { orange: 55, green: 150, blue: 255 } as const
export type AccentId = keyof typeof accentHues

/**
 * Turn `ember` to an accent hue. Lightness moves until the color reads on every surface;
 * `on-accent` stays when it still reads, otherwise black or white.
 */
export function paintAccent(
    ember: string,
    onAccent: string,
    hue: number,
    surfaces: string[],
    light: boolean,
): { ember: string; onAccent: string } | null {
    const chroma = chromaOf(ember)
    let lightness = lightnessOf(ember)
    const readable = (color: string) => surfaces.every((surface) => contrast(color, surface) >= 4.5)
    let painted = fromHue(lightness, chroma, hue)
    for (let step = 0; step < 80 && !readable(painted); step++) {
        lightness = light ? lightness - 0.01 : lightness + 0.01
        if (lightness <= 0.05 || lightness >= 0.98) return null
        painted = fromHue(lightness, chroma, hue)
    }
    if (!readable(painted)) return null
    const ink =
        contrast(onAccent, painted) >= 4.5
            ? onAccent
            : contrast('#000000', painted) >= contrast('#ffffff', painted)
              ? '#000000'
              : '#ffffff'
    if (contrast(ink, painted) < 4.5) return null
    return { ember: painted, onAccent: ink }
}
