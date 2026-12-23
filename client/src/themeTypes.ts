export type TypeFace = {
    fontFamily: string
    fontSize: number
    lineHeight: number
    fontWeight: '400' | '500' | '600' | '700'
    letterSpacing: number
}
export type TypeTokens = {
    title: TypeFace
    chatName: TypeFace
    heading: TypeFace
    name: TypeFace
    body: TypeFace
    reading: TypeFace
    sub: TypeFace
    caption: TypeFace
    mono: TypeFace
    numerals: TypeFace
    measure: number
    measureWidth: number
    interfaceFamily: string
    machineFamily: string
    readingFamily: string
    machineNumerals: boolean
}
export type MotionTokens = {
    reduced: boolean
    animate: boolean
    live: 'loop' | 'fade'
    bloom: number
    breath: number
    travel: number
    travelLine: number
    fast: number
    base: number
    slow: number
    curve: readonly [0.2, 0.8, 0.2, 1]
}
export type DensityTokens = {
    spacing: number
    space: number[]
    control: { pointer: number; touch: number }
    row: { pointer: number; touch: number }
    composerLines: number
    pointer: number
    touch: number
}
export type ShapeTokens = {
    corners: 'faceted' | 'square' | 'ticked' | 'rounded'
    cut: { control: number; frame: number }
    registration: boolean
    radius: { control: number; card: number; sheet: number }
    line: number
    iconStroke: number
}
export type SurfaceTokens = {
    levels: number
    yard: { texture: 'dots' | 'lines' | 'grid' | 'none'; strength: number; step: number; color: string }
    conversation: 'document' | 'bubbles'
    scrim: string
}
export type CharacterTokens = {
    head: { lightness: number; chroma: number }
    facet: number
    line: number
    visor: 'band' | 'outlined'
}
export type LookOptions = {
    reducedMotion?: boolean
    readingScale?: number
    avatarMotion?: boolean
}
export type Colors = {
    quiet?: boolean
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
    caption?: string
    intent: string
    on: string
    delegation?: string
    warning?: string
    success?: string
    live: string
    error: string
    mine: string
    edge: string
    type?: TypeTokens
    motion?: MotionTokens
    density?: DensityTokens
    shape?: ShapeTokens
    surfaces?: SurfaceTokens
    charactersDraw?: CharacterTokens
}
export type Mode = 'system' | 'dark' | 'light' | 'black'
export type Appearance = { themeId: string; mode: Mode; accent: string; liveness: string }
export type Variant = { id: string; name: string; light: Colors; dark: Colors; black: Colors }
export type Choice = {
    source?: string
    intent?: string
    group?: 'professional' | 'expressive'
    id: string
    name: string
    variants: Variant[]
}
