type Style = Readonly<Record<string, unknown>>

/** Turns and scales a view around its own origin. Windows ignores that origin and uses the top left corner. */
export function turnStyle(style: Style | undefined) {
    if (!Array.isArray(style?.transform)) return style
    const down = style.transformOrigin === 'bottom center' ? 100 : 50
    return {
        ...style,
        transformOrigin: undefined,
        transform: [
            { translateX: '50%' }, { translateY: `${down}%` }, ...style.transform,
            { translateX: '-50%' }, { translateY: `-${down}%` },
        ],
    }
}

const corners = ['borderRadius', 'borderTopLeftRadius', 'borderTopRightRadius', 'borderBottomLeftRadius', 'borderBottomRightRadius']

/** The style of a layer that fills a view inside its border, or nothing when the view needs none. */
export function fillStyle(style: Style | undefined, children: unknown) {
    if (!style?.backgroundColor || children === undefined || children === null || children === false) return
    const border = typeof style.borderWidth === 'number' ? style.borderWidth : 0
    const fill: Record<string, unknown> = {
        position: 'absolute', left: 0, top: 0, right: 0, bottom: 0, backgroundColor: style.backgroundColor,
    }
    for (const corner of corners) {
        const radius = style[corner]
        if (radius !== undefined) fill[corner] = typeof radius === 'number' ? Math.max(0, radius - border) : radius
    }
    return fill
}

/**
 * Windows draws the background and the lines of a part of a text only when the part has another color
 * than the text around it, or an opacity of its own.
 */
export function partStyle<T extends { backgroundColor?: unknown; textDecorationLine?: unknown; opacity?: unknown }>(style?: T) {
    if (!style || style.opacity !== undefined || !(style.backgroundColor || style.textDecorationLine)) return style
    return { ...style, opacity: 1 }
}
