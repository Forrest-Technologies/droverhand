import React from 'react'
import Base from 'react-native-windows/Libraries/Components/View/View'
import StyleSheet from 'react-native-windows/Libraries/StyleSheet/StyleSheet'
import { fillStyle, turnStyle } from '../src/windowsFill'
import { LiveRegion, isLive } from './LiveRegion'

// React Native for Windows 0.85 draws a first child behind its parent's background when the child
// arrives after the background. Here the background is a child too, so the order is always right.
// It also turns and scales every view around its corner, so the view moves there and back.
// bundle.cjs puts this in place of the original. Remove both when a release holds the fix:
// https://github.com/microsoft/react-native-windows/blob/main/vnext/Microsoft.ReactNative/Fabric/Composition/CompositionViewComponentView.cpp
export default function View(props) {
    const style = turnStyle(StyleSheet.flatten(props.style))
    const fill = fillStyle(style, props.children)
    const view = (
        <Base {...props} style={fill ? { ...style, backgroundColor: undefined } : style}>
            {fill ? <Base key="fill" style={fill} pointerEvents="none" accessible={false} /> : null}
            {props.children}
        </Base>
    )
    return isLive(props) ? <LiveRegion.Provider value>{view}</LiveRegion.Provider> : view
}
