import React from 'react'
import { useWindowDimensions } from 'react-native'
import Base from 'react-native-windows/Libraries/Components/ScrollView/ScrollViewNativeComponent'
import useMergeRefs from 'react-native-windows/Libraries/Utilities/useMergeRefs'
import { windowsModule } from '../src/windowsNative'
import { watchScrollBars } from '../src/windowsScrollBars'

export * from 'react-native-windows/Libraries/Components/ScrollView/ScrollViewNativeComponent'

// The identifier that React Native for Windows gives the mouse, and never a finger.
const mouse = 1
// The width of its scroll bars with their margin.
const bar = 13

const mounted = () => windowsModule('Drover').viewsMounted()

function useScrollBars() {
    const [bars, show] = React.useState({ down: false, across: false })
    const [watch] = React.useState(() => watchScrollBars(mounted, show))
    const { scale } = useWindowDimensions()
    React.useEffect(() => watch.rescale(), [watch, scale])
    React.useEffect(() => () => watch.stop(), [watch])
    return { bars, watch }
}

function onScrollBar(view, { down, across }, { pageX, pageY }) {
    let found = false
    view.measure((_x, _y, width, height, left, top) => {
        const x = pageX - left
        const y = pageY - top
        if (x < 0 || y < 0 || x > width || y > height) return
        found = (down && x >= width - bar) || (across && y >= height - bar)
    })
    return found
}

// A press in a dialog also reaches the scroll view that opened the dialog, with places of another window.
function inDialog(element, view) {
    for (let at = element; at && at !== view; at = at.parentElement) {
        if (at.tagName?.endsWith('ModalHostView')) return true
    }
    return false
}

/**
 * A scroll view takes a press away from the button under it when it scrolls during the press, for example
 * while a reply arrives. A mouse never scrolls the content by dragging, and Windows itself ends a touch
 * that starts to scroll, so here only a press on a scroll bar belongs to the scroll view. The row under
 * the bar would hear it too.
 */
export default function ScrollViewNativeComponent({ ref, children, ...props }) {
    const view = React.useRef(null)
    const refs = useMergeRefs(ref, view)
    const { bars: needed, watch } = useScrollBars()
    const bars = {
        down: needed.down && props.showsVerticalScrollIndicator !== false,
        across: needed.across && props.showsHorizontalScrollIndicator !== false,
    }
    const content = React.Children.only(children)
    return (
        <Base
            {...props}
            ref={refs}
            showsVerticalScrollIndicator={bars.down}
            showsHorizontalScrollIndicator={bars.across}
            onLayout={(event) => {
                watch.framed(event.nativeEvent.layout)
                props.onLayout?.(event)
            }}
            onScrollShouldSetResponder={() => false}
            onStartShouldSetResponderCapture={(event) => {
                if (!view.current || inDialog(event.target, view.current)) return false
                if (event.nativeEvent.identifier === mouse) return onScrollBar(view.current, bars, event.nativeEvent)
                return !!props.onStartShouldSetResponderCapture?.(event)
            }}
        >
            {React.cloneElement(content, {
                onLayout(event) {
                    const { x, y, width, height } = event.nativeEvent.layout
                    watch.filled({ width: x + width, height: y + height })
                    content.props.onLayout?.(event)
                },
            })}
        </Base>
    )
}
