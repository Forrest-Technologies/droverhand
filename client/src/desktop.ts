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

// Catalyst scales an iPad window down on the Mac. Compensate in logical
// points, then apply the person's zoom. Keep the system font scale for
// deciding how much room a column needs. Native text already applies it.
export function settingsLayout(width: number, height: number, catalyst: boolean, zoom: number, fontScale: number) {
    if (width < 800 && !catalyst && zoom === 1) return
    const scale = catalyst ? 1.25 : 1
    const space = (value: number) => Math.round(value * scale)
    const size = (value: number) => Math.round(value * scale * zoom)
    const type = (font: number, line: number) => ({ fontSize: size(font), lineHeight: size(line) })
    const fit = Math.max(1, scale * zoom * fontScale)
    const inset = { padding: space(24), gap: space(20) }
    const target = Math.max(44, size(48))
    const workspace = space(1240)
    const inline = Math.round(592 * fit)
    return {
        text: {
            title: type(24, 32), chatName: type(20, 28), name: type(17, 24),
            body: type(17, 26), sub: type(15, 22), mono: type(15, 23),
        },
        target, icon: size(22), button: size(16),
        input: { minHeight: target, fontSize: size(17), paddingHorizontal: space(16) },
        writing: { lineHeight: size(27), paddingVertical: space(12), fontWeight: '400' as const },
        inset, workspace,
        page: { ...inset, maxWidth: space(960) },
        columns: { ...inset, maxWidth: workspace, gap: space(40) },
        column: { flexBasis: Math.round(328 * fit), gap: space(12) },
        inspector: Math.min(Math.round(width * 0.74), space(752)),
        menu: Math.round(216 * fit),
        split: Math.round(736 * fit),
        navigation: Math.round(336 * fit),
        railRatio: 0.35,
        access: { flexDirection: 'row', flexWrap: 'wrap', gap: space(24), alignItems: 'flex-start' } as const,
        bots: { flexBasis: inline, flexGrow: 2, flexShrink: 1 },
        server: { flexBasis: Math.round(296 * fit), flexGrow: 1, flexShrink: 1, padding: space(20), gap: space(12) },
        inline,
        pairedFields: Math.round(640 * fit),
        twoColumns: Math.round(888 * fit),
        instructions: Math.max(space(248), Math.min(space(640), Math.round(height * 0.45))),
        description: space(168),
        shortDescription: space(116),
        stepsBelow: Math.max(space(320), height - space(440)),
        steps: Math.max(space(320), height - space(252)),
    }
}
export type SettingsLayout = NonNullable<ReturnType<typeof settingsLayout>>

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
