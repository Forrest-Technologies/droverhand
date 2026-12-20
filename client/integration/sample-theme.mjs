// The space theme the disposable smoke imports: the repository's built-in theme file under the
// sample theme id and name of docs/architecture/17-extensions.md. The smoke only lists it.
import day from '../assets/daybreak.json' with { type: 'json' }

export const sampleTheme = { ...day, id: 'sample-dusk', name: 'Sample dusk' }

export const sampleThemeExtension = {
    version: 2,
    id: 'sample.1854.theme',
    name: 'Sample 1854 theme extension',
    description: 'Inert sample theme for the #1854 roundtrip.',
    contents: [{ kind: 'theme', theme: sampleTheme }],
}
