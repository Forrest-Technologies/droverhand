type Style = Readonly<Record<string, unknown>>

/** Moves the origin of a transform by half the view, because Windows measures it from the corner, not the center. */
export function turnStyle(style: Style | undefined) {
    if (!style?.transform) return style
    return { ...style, transformOrigin: ['100%', style.transformOrigin === 'bottom center' ? '150%' : '100%', 0] }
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
