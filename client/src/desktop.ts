import type { Colors, TypeFace } from './themeTypes'

const sidebarWidths = { Narrow: 300, Regular: 320, Roomy: 340 } as const

// Catalyst runs the tablet interface in a scaled window. Use larger logical
// metrics there without changing the app's idiom or scaling the React root.
export function desktopLayout(width: number, catalyst: boolean, zoom: number, sidebar: keyof typeof sidebarWidths) {
    if (width < 1000 && !catalyst) return
    const wide = width >= 1000
    const scale = catalyst ? 1.1 : 1
    const size = (value: number) => Math.round(value * scale * zoom)
    const column = Math.round(Math.min(1100, Math.max(960, width * 0.62)) * scale)
    return {
        wide,
        column,
        wideColumn: column + 200,
        rail: Math.round((sidebarWidths[sidebar] ?? sidebarWidths.Regular) * scale),
        collapsed: Math.max(76, size(50) + 24),
        inset: 28,
        gap: 12,
        portrait: size(46),
        header: size(54),
        icon: size(24),
        target: Math.max(48, size(50)),
        navHeight: '52%' as const,
        reading: size(19),
        typeScale: scale * zoom,
        leading: size(29),
        text: {
            name: { fontSize: size(19), lineHeight: size(26) },
            chatName: { fontSize: size(23), lineHeight: size(30) },
            body: { fontSize: size(18), lineHeight: size(26) },
            sub: { fontSize: size(16), lineHeight: size(23) },
            mono: { fontSize: size(16), lineHeight: size(24) },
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
        const lineHeight = Math.max(desktop.leading, Math.round(face.lineHeight * fontSize / face.fontSize))
        return { ...face, fontSize, lineHeight }
    }
    return { ...colors, type: { ...type, reading: resize(type.reading), heading: resize(type.heading) } }
}
