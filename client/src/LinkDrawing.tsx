import React, { useEffect, useMemo, useRef, useState } from 'react'
import { PanResponder, Platform, View } from 'react-native'
import { watchDrawing } from './drawingInput'
import { counted, type KnowledgeGraph } from './knowledge'
import { dotName, drawingOf, fit, places, roomForTitles, zoomed, type Dot, type Drawing, type Place, type View as Shown } from './knowledgeGraph'
import { Heading } from './KnowledgePieces'
import { Pressable } from './Pressable'
import { knowledgeLayout as k, layout, useTheme } from './theme'
import { Button, T, s } from './ui'

type Props = {
    graph: KnowledgeGraph
    selected?: string
    openPage: (page: string) => void
    create: (path: string) => void
}

/** Pages as dots and their links as lines. The places are worked out once, and nothing moves by itself. */
export default function LinkDrawing({ graph, selected, openPage, create }: Props) {
    const c = useTheme()
    const drawing = useMemo(() => drawingOf(graph), [graph])
    const spots = useMemo(() => places(drawing), [drawing])
    const [size, measure] = useState({ width: 0, height: 0 })
    const [moved, move] = useState<{ drawing: Drawing; view: Shown }>()
    const [lit, light] = useState<string>()
    const [chosen, choose] = useState<string>()
    const box = useRef<React.ComponentRef<typeof View>>(null)
    const fitted = useMemo(() => fit(spots.values(), size.width, size.height, k.label / 2, k.link), [spots, size])
    const view = moved?.drawing === drawing ? moved.view : fitted
    const middle = { x: size.width / 2, y: size.height / 2 }
    const set = (next: Shown) => move({ drawing, view: next })
    const zoom = (factor: number, at: Place = middle) => set(zoomed(view, factor, at, k.smallest, k.largest))

    const wheel = React.useEffectEvent((notches: number, at: Place) => zoom(k.zoom ** notches, at))
    // A view with a size is one that Windows has made.
    const laid = size.width > 0
    useEffect(() => laid && box.current ? watchDrawing(box.current, { wheel: (notches, at) => wheel(notches, at) }) : undefined, [laid])

    const held = useRef<{ view: Shown; x: number; y: number; apart: number }>(undefined)
    function drag(fingers: readonly { pageX: number; pageY: number }[]) {
        const x = fingers.reduce((sum, finger) => sum + finger.pageX, 0) / fingers.length
        const y = fingers.reduce((sum, finger) => sum + finger.pageY, 0) / fingers.length
        const apart = fingers.length > 1 ? Math.hypot(fingers[0].pageX - fingers[1].pageX, fingers[0].pageY - fingers[1].pageY) : 0
        const last = held.current
        // A finger more or less starts a new move, so the drawing does not jump.
        if (!last || !!last.apart !== !!apart) return void (held.current = { view, x, y, apart })
        const next = { ...last.view, x: last.view.x + x - last.x, y: last.view.y + y - last.y }
        if (!apart) return set(next)
        box.current?.measureInWindow((left, top) =>
            set(zoomed(next, apart / last.apart, { x: x - left, y: y - top }, k.smallest, k.largest)))
    }
    const hand = useRef(drag)
    hand.current = drag
    const [pan] = useState(() => PanResponder.create({
        onMoveShouldSetPanResponder: (event, { dx, dy }) =>
            event.nativeEvent.touches.length > 1 || Math.hypot(dx, dy) > layout.small,
        onPanResponderGrant: () => { held.current = undefined },
        onPanResponderMove: ({ nativeEvent }) => hand.current(nativeEvent.touches.length ? nativeEvent.touches : [nativeEvent]),
        onPanResponderTerminationRequest: () => false,
    }))

    function bring(key: string) {
        light(key)
        const spot = spots.get(key)!
        const x = spot.x * view.scale + view.x, y = spot.y * view.scale + view.y
        const edge = layout.target / 2
        if (x < edge || y < edge || x > size.width - edge || y > size.height - edge)
            set({ ...view, x: middle.x - spot.x * view.scale, y: middle.y - spot.y * view.scale })
    }
    const press = (dot: Dot) => {
        if (chosen !== dot.key) return choose(dot.key)
        if (dot.page) openPage(dot.page.id)
        else create(dot.path)
    }
    const shown = drawing.dots.find(dot => dot.key === chosen)
    const left = Math.round(view.x), top = Math.round(view.y)
    // React Native for Windows leaves transforms out when it looks for what is under the mouse, and when it tells
    // a screen reader where things are.
    const moves = Platform.OS === 'windows' ? { left, top } : { transform: [{ translateX: left }, { translateY: top }] }
    const actions = useRef({ press, bring, light })
    actions.current = { press, bring, light }
    return (
        <View style={s.fill}>
            <View style={[s.row, { paddingHorizontal: layout.gap }]}>
                <Button title="Zoom in" icon="+" press={() => zoom(k.zoom)} />
                <Button title="Zoom out" icon="−" press={() => zoom(1 / k.zoom)} />
                <Button title="Fit" press={() => move(undefined)} />
            </View>
            <View ref={box} role="group" accessibilityLabel="Links between pages" testID="link-drawing"
                onLayout={({ nativeEvent: { layout: { width, height } } }) => measure({ width, height })}
                {...pan.panHandlers} style={[s.fill, { overflow: 'hidden' }, Platform.OS === 'web' && { userSelect: 'none' } as object]}>
                {!!size.width && <View style={{ position: 'absolute', ...moves }}>
                    <Layer {...{ drawing, spots, selected, actions }} scale={view.scale} lit={lit ?? chosen} />
                </View>}
            </View>
            {shown && <View accessibilityLiveRegion="polite" style={{ borderTopWidth: layout.line, borderColor: c.line, padding: layout.inset }}>
                <Heading level={2} kind="name">{shown.title}</Heading>
                {shown.page ? <>
                    <T kind="sub">Links to {counted(drawing.lines.filter(line => line.from === shown.key).length, 'page')}</T>
                    <T kind="sub">Linked from {counted(drawing.lines.filter(line => line.to === shown.key).length, 'page')}</T>
                    <Button title="Open page" style={s.listAction} press={() => press(shown)} />
                </> : <>
                    <T kind="sub">No page is here yet.</T>
                    <Button title="New page" mark="Plus" style={s.listAction} press={() => press(shown)} />
                </>}
            </View>}
        </View>
    )
}

type Actions = { press: (dot: Dot) => void; bring: (key: string) => void; light: (key?: string) => void }

// Moving the drawing does not draw it again. Only a new size or another lit page does.
const Layer = React.memo(function Layer({ drawing, spots, scale, lit, selected, actions }: {
    drawing: Drawing
    spots: Map<string, Place>
    scale: number
    lit?: string
    selected?: string
    actions: React.RefObject<Actions>
}) {
    const c = useTheme()
    const { dots, lines } = drawing
    const at = (key: string) => {
        const { x, y } = spots.get(key)!
        return { x: Math.round(x * scale), y: Math.round(y * scale) }
    }
    const near = new Set(lit ? [lit, ...lines.flatMap(line => line.from === lit ? [line.to] : line.to === lit ? [line.from] : [])] : [])
    const always = new Set([lit, selected].filter(key => key !== undefined))
    const titled = roomForTitles(dots.map(({ key, title }) => ({
        key, ...at(key), width: Math.min(k.label, title.length * layout.gap),
    })), s.sub.lineHeight + k.dot, always)
    return <>
        {lines.map(({ from, to }, index) => {
            const a = at(from), b = at(to)
            const long = Math.hypot(b.x - a.x, b.y - a.y)
            if (long < k.dot) return null
            const color = !lit ? c.edge : from === lit || to === lit ? c.ink : c.line
            return (
                <View key={index} style={{
                    position: 'absolute', left: (a.x + b.x - long) / 2, top: (a.y + b.y - layout.line) / 2, width: long, height: layout.line,
                    backgroundColor: color, transform: [{ rotate: Math.atan2(b.y - a.y, b.x - a.x) + 'rad' }], pointerEvents: 'none',
                }}>
                    <View style={{
                        position: 'absolute', right: k.dot / 2, top: (layout.line - 2 * k.arrow) / 2, width: 0, height: 0,
                        borderTopWidth: k.arrow, borderBottomWidth: k.arrow, borderLeftWidth: 2 * k.arrow,
                        borderTopColor: 'transparent', borderBottomColor: 'transparent', borderLeftColor: color,
                    }} />
                </View>
            )
        })}
        {dots.map(dot => {
            const { x, y } = at(dot.key)
            const quiet = !!lit && !near.has(dot.key)
            const color = dot.key === selected ? c.intent : dot.key === lit ? c.ink : c.sub
            return (
                <React.Fragment key={dot.key}>
                    <Pressable accessibilityRole="button" accessibilityLabel={dotName(dot, lines)}
                        {...(Platform.OS === 'web' ? { 'aria-current': dot.key === selected ? 'page' as const : undefined } : {})}
                        onPress={() => actions.current.press(dot)} onFocus={() => actions.current.bring(dot.key)}
                        onBlur={() => actions.current.light()} onHoverIn={() => actions.current.light(dot.key)}
                        onHoverOut={() => actions.current.light()}
                        style={[s.center, { position: 'absolute', left: x - layout.target / 2, top: y - layout.target / 2,
                            width: layout.target, height: layout.target, borderRadius: layout.target / 2, outlineColor: c.sub }]}>
                        <View style={{ width: k.dot, height: k.dot, borderRadius: k.dot / 2, borderWidth: dot.page ? 0 : layout.line,
                            borderColor: color, backgroundColor: dot.page ? color : c.base }} />
                    </Pressable>
                    {titled.has(dot.key) && <View aria-hidden style={{ position: 'absolute', left: x - k.label / 2, top: y + k.dot / 2 + layout.tiny,
                        width: k.label, pointerEvents: 'none' }}>
                        <T kind="sub" center one color={dot.key === selected ? c.intent : quiet || !dot.page ? c.caption ?? c.sub : c.ink}>{dot.title}</T>
                    </View>}
                </React.Fragment>
            )
        })}
    </>
})
