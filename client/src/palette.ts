import day from '../assets/daybreak.json' with { type: 'json' }

type ThemeColor = Record<string, string>

/** The built-in catalog the startup screen asks for before a space is chosen. */
export function builtinThemes() {
    const dark = day.dark.color
    const light = day.light.color
    return [
        {
            id: day.id,
            name: day.name,
            variants: [
                {
                    id: 'theme',
                    name: 'Theme color',
                    light: surfaces(light, true, false),
                    dark: surfaces(dark, false, false),
                    black: surfaces(dark, false, true),
                },
            ],
        },
    ]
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
