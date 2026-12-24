export const levels = ['private', 'standard', 'detailed'] as const
export type Level = typeof levels[number]

export function readLevel(value: unknown): Level {
    if (value == null) return 'standard'
    return value === 'standard' || value === 'detailed' ? value : 'private'
}

export function shortText(value?: string): string {
    const text = (value ?? '').replace(/[\u202a-\u202e\u2066-\u2069]/g, '').replace(/[\s\u0000-\u001f\u007f]+/g, ' ').trim()
    const chars = Array.from(text)
    return chars.length > 140 ? chars.slice(0, 139).join('') + '…' : text
}
