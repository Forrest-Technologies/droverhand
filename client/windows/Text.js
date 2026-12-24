import React from 'react'
import Base from 'react-native-windows/Libraries/Text/Text'
import StyleSheet from 'react-native-windows/Libraries/StyleSheet/StyleSheet'
import { partStyle } from '../src/windowsFill'
import { useAnnouncement } from './LiveRegion'
import TextAncestorContext from 'react-native-windows/Libraries/Text/TextAncestorContext'

// React Native for Windows 0.85 keeps the old line breaks when only the width of a text changes.
// A new ellipsize mode makes it lay the text out again, and it draws "middle" and "tail" alike.
// bundle.cjs puts this in place of the original. Remove both when a release resets the text here:
// https://github.com/microsoft/react-native-windows/blob/main/vnext/Microsoft.ReactNative/Fabric/Composition/ParagraphComponentView.cpp
export default function Text(props) {
    const nested = React.useContext(TextAncestorContext)
    const width = React.useRef(undefined)
    const [odd, setOdd] = React.useState(false)
    useAnnouncement(props, nested)
    if (nested) return <Base {...props} style={partStyle(StyleSheet.flatten(props.style))} />
    function measure(event) {
        const next = event.nativeEvent.layout.width
        if (width.current !== undefined && width.current !== next) setOdd((value) => !value)
        width.current = next
        props.onLayout?.(event)
    }
    return <Base {...props} ellipsizeMode={odd ? 'middle' : 'tail'} onLayout={measure} />
}
