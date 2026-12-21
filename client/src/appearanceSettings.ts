import type { Appearance, Choice, TypeFace } from './themeTypes'

export type Reading = {
    readingScale: 1 | 1.25 | 1.5 | 2
    avatarMotion: boolean
}
export const defaultReading: Reading = { readingScale: 1, avatarMotion: true }

// The local record contains only personal overrides. Never persist resolved extension tokens.
export function projectReading(value: unknown): Reading {
    if (value && typeof value === 'object' && 'readingScale' in value && 'avatarMotion' in value) {
        const { readingScale, avatarMotion } = value
        if ((readingScale === 1 || readingScale === 1.25 || readingScale === 1.5 || readingScale === 2) &&
            typeof avatarMotion === 'boolean') return { readingScale, avatarMotion }
    }
    throw new Error('Couldn’t read text and motion preferences.')
}

export function sameTheme(a: Appearance, b: Appearance) {
    return a.themeId === b.themeId && a.mode === b.mode && a.accent === b.accent
}

export function previewTheme(appearance: Appearance, choice: Choice): Appearance {
    if (choice.id === appearance.themeId && choice.variants.some(v => v.id === appearance.accent)) return appearance
    return { ...appearance, themeId: choice.id, accent: choice.variants[0].id }
}

export function themeGroups(choices: Choice[]) {
    const professional = choices.filter(choice => choice.group !== 'expressive')
    const expressive = choices.filter(choice => choice.group === 'expressive')
    return professional.length && expressive.length
        ? [{ title: 'Professional', items: professional }, { title: 'Expressive', items: expressive }]
        : [{ title: '', items: choices }]
}

// Format 1 bounds the base size but has no upper limit on heading and label steps.
// Keep unusually large headings legible at the user's selected reading scale.
export function readingHeading(value: TypeFace, reading: TypeFace) {
    return value.fontSize <= reading.fontSize * 2
        ? value : { ...reading, fontWeight: value.fontWeight }
}
