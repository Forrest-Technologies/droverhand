// These are stable wire values. The original drawings remain the fallback for an absent recipe.
export const families = ['beacon', 'fox', 'orbit', 'sprout'] as const
export const colors = ['amber', 'coral', 'rose', 'iris', 'sky', 'jade'] as const
export const expressions = ['bright', 'curious', 'happy', 'wink'] as const
export const tilts = ['left', 'level', 'right'] as const
export type Character = {
    family: typeof families[number]
    color: typeof colors[number]
    expression: typeof expressions[number]
    tilt: typeof tilts[number]
}

export const presets: Record<Character['family'], Character> = {
    beacon: { family: 'beacon', color: 'sky', expression: 'happy', tilt: 'level' },
    fox: { family: 'fox', color: 'amber', expression: 'bright', tilt: 'left' },
    orbit: { family: 'orbit', color: 'rose', expression: 'curious', tilt: 'level' },
    sprout: { family: 'sprout', color: 'iris', expression: 'wink', tilt: 'right' },
}

// Index of the readable theme hue nearest each shell pigment.
export const characterHue: Record<Character['color'], number> = {
    amber: 3, coral: 1, rose: 0, iris: 10, sky: 7, jade: 6,
}

// The same automatic look is used for the rail, conversation and editor.
export const officeLooks: Character[] = [
    presets.beacon,
    { ...presets.fox, color: 'coral' },
    presets.orbit,
    { ...presets.orbit, color: 'jade', expression: 'bright' },
    { ...presets.fox, color: 'iris', tilt: 'right' },
    { ...presets.sprout, color: 'amber' },
]

export function readCharacter(value: unknown): Character | undefined {
    if (!value || typeof value !== 'object') return
    const { family, color, expression, tilt } = value as Character
    if (families.includes(family) && colors.includes(color) && expressions.includes(expression) && tilts.includes(tilt)) {
        return { family, color, expression, tilt }
    }
}

export function sameCharacter(a?: Character, b?: Character) {
    return a?.family === b?.family && a?.color === b?.color &&
        a?.expression === b?.expression && a?.tilt === b?.tilt
}

export function randomCharacter(previous: Character, random = Math.random): Character {
    const pick = <T>(values: readonly T[]) => values[Math.floor(random() * values.length)]
    return {
        family: pick(families.filter(family => family !== previous.family)),
        color: pick(colors.filter(color => color !== previous.color)),
        expression: pick(expressions),
        tilt: pick(tilts),
    }
}

export function label(value: string) {
    return value[0].toUpperCase() + value.slice(1)
}

export function characterName(value: Character) {
    return label(value.color) + ' ' + label(value.family)
}
