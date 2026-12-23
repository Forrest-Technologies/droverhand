import React from 'react'
import Base from 'react-native-windows/Libraries/Components/ScrollView/ScrollViewNativeComponent'
import useMergeRefs from 'react-native-windows/Libraries/Utilities/useMergeRefs'

export * from 'react-native-windows/Libraries/Components/ScrollView/ScrollViewNativeComponent'

// The identifier that React Native for Windows gives the mouse, and never a finger.
const mouse = 1
// The width of its scroll bars with their margin.
const bar = 13

function onScrollBar(view, { showsVerticalScrollIndicator: down, showsHorizontalScrollIndicator: across }, { pageX, pageY }) {
    let found = false
    view.measure((_x, _y, width, height, left, top) => {
        const x = pageX - left
        const y = pageY - top
        if (x < 0 || y < 0 || x > width || y > height) return
        found = (down !== false && view.scrollHeight > view.clientHeight && x >= width - bar)
            || (across !== false && view.scrollWidth > view.clientWidth && y >= height - bar)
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
export default function ScrollViewNativeComponent({ ref, ...props }) {
    const view = React.useRef(null)
    const refs = useMergeRefs(ref, view)
    return (
        <Base
            {...props}
            ref={refs}
            onScrollShouldSetResponder={() => false}
            onStartShouldSetResponderCapture={(event) => {
                if (!view.current || inDialog(event.target, view.current)) return false
                if (event.nativeEvent.identifier === mouse) return onScrollBar(view.current, props, event.nativeEvent)
                return !!props.onStartShouldSetResponderCapture?.(event)
            }}
        />
    )
}
