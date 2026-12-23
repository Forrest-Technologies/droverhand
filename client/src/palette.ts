import office from '../assets/front-office.json' with { type: 'json' }
import day from '../assets/daybreak.json' with { type: 'json' }
import { themeFileOf } from './themeFile.ts'
import { choiceFromTheme } from './themeTokens.ts'
import type { Choice } from './themeTypes.ts'

const checked = themeFileOf(day)
if (!checked) throw new Error('Daybreak failed the theme gates.')
const daybreak = checked
const defaultFile = themeFileOf(office)
if (!defaultFile) throw new Error('Front Office failed the theme gates.')
const frontOffice = defaultFile
export const defaultThemeId = frontOffice.id

type ThemeColor = Record<string, string>

/** The built-in catalog the startup screen asks for before a space is chosen. */
export function builtinThemes(): Choice[] {
    return [choiceFromTheme(daybreak), choiceFromTheme(frontOffice)]
}

export function builtinTheme() {
    return daybreak
}

export function surfaces(source: ThemeColor, light: boolean, black: boolean) {
    const base = black ? '#000000' : source['bg-0']
    const panel = black ? source['bg-0'] : source['bg-1']
    const card = black ? source['bg-1'] : source['bg-2']
    const over = black ? source['bg-2'] : source['bg-3']
    return {
        light,
        base,
        panel,
        card,
        over,
        line: source.line,
        ink: source.text,
        sub: source['text-2'],
        intent: source.ember,
        on: source['on-accent'],
        live: source.ion,
        delegation: source.violet,
        warning: source.warn,
        success: source.ok,
        error: source.danger,
        mine: over,
        edge: source['text-2'],
    }
}
