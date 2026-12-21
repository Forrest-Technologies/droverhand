// An extension's theme file is untrusted data. This checks it on the device against the closed v1
// format and gates of docs/architecture/09-design-direction.md. Only validated files become choices.

import { builtinThemes } from './palette.ts'
import { isRecord, readThemeFile, type ThemeFile } from './themeFile.ts'
import { choiceFromTheme } from './themeTokens.ts'
import type { SpaceThemeFile } from './view.ts'

export type { ThemeFile }
export type SpaceTheme = SpaceThemeFile & { theme: ThemeFile }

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

/** Render the checked palettes, accents, conversation tint, type, density, shape and motion. */
export function extensionChoices(records: readonly SpaceThemeFile[]) {
    return readSpaceThemes(records).map(({ source, theme }) => choiceFromTheme(theme, source))
}
