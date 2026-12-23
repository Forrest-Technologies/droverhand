import type { Colors, TypeFace } from './themeTypes'

const sidebarWidths = { Narrow: 300, Regular: 320, Roomy: 340 } as const

// Catalyst runs the tablet interface in a scaled window. Use larger logical
// metrics there without changing the app's idiom or scaling the React root.
export function desktopLayout(width: number, catalyst: boolean, zoom: number, sidebar: keyof typeof sidebarWidths, quiet = false) {
    if (width < 1000 && !catalyst) return
    const wide = width >= 1000
    const scale = catalyst ? 1.1 : 1
    const size = (value: number) => Math.round(value * scale * zoom)
    // Standard includes both 28 point gutters. Wide and Full remain independent choices.
    const column = Math.round((quiet ? 776 : Math.min(1100, Math.max(960, width * 0.62))) * scale)
    const rails = quiet ? { Narrow: 244, Regular: 276, Roomy: 340 } : sidebarWidths
    return {
        wide,
        column,
        wideColumn: quiet ? Math.round(1080 * scale) : column + 200,
        rail: Math.round((rails[sidebar] ?? rails.Regular) * scale),
        collapsed: Math.max(76, size(50) + 24),
        inset: 28,
        gap: 12,
        portrait: size(36),
        header: size(32),
        icon: size(20),
        target: Math.max(44, size(44)),
        navHeight: '52%' as const,
        reading: size(quiet ? 17 : 19),
        typeScale: scale * zoom,
        leading: size(quiet ? 27 : 29),
        text: {
            name: { fontSize: size(15), lineHeight: size(21) },
            chatName: { fontSize: size(17), lineHeight: size(23) },
            body: { fontSize: size(15), lineHeight: size(22) },
            sub: { fontSize: size(13), lineHeight: size(19) },
            mono: { fontSize: size(14), lineHeight: size(21) },
        },
    }
}
export type Desktop = NonNullable<ReturnType<typeof desktopLayout>>

export function desktopTheme(colors: Colors, desktop: Desktop) {
    const type = colors.type
    if (!type) return colors
    // Preserve larger explicit sizes, including the 200% setting. Zoom is
    // independent of the saved per-space appearance.
    const resize = (face: TypeFace): TypeFace => {
        const fontSize = Math.max(desktop.reading, Math.round(face.fontSize * desktop.typeScale))
        const lineHeight = fontSize === desktop.reading
            ? desktop.leading : Math.max(desktop.leading, Math.round(face.lineHeight * fontSize / face.fontSize))
        return { ...face, fontSize, lineHeight }
    }
    return { ...colors, type: { ...type, reading: resize(type.reading), heading: resize(type.heading) } }
}
