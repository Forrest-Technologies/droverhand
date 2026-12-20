import type { ExtensionSummary } from './extensions.ts'

// Only declared non-secret values may survive a failed connection attempt.
export function extensionFields(item: ExtensionSummary, values = item.filledSettings): Record<string, string> {
    return Object.fromEntries(item.parts.settings.map(field => [
        field.key,
        field.type === 'secret' ? '' : values[field.key] ?? field.default ?? (field.type === 'toggle' ? 'false' : ''),
    ]))
}
