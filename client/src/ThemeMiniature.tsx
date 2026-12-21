import React from 'react'
import { View } from 'react-native'
import { Theme, cardLayout, editor, type Colors } from './theme'
import { Face, Icon, s } from './ui'

// Lines stand in for content. No sample activity, focus stops or live animations.
export function ThemeMiniature({ colors: c }: { colors: Colors }) {
    const gap = editor.small
    const radius = c.shape?.radius.control ?? cardLayout.radius
    return (
        <Theme.Provider value={c}>
            <View aria-hidden importantForAccessibility="no-hide-descendants" pointerEvents="none"
                testID="theme-miniature" style={{
                    width: editor.preview, backgroundColor: c.base, padding: editor.gap,
                    borderRadius: s.button.borderRadius, gap,
                }}>
                <View style={[s.row, { gap }]}>
                    <Face size={editor.icon} />
                    <View style={[s.fill, {
                        backgroundColor: c.document ? c.base : c.card,
                        borderRadius: radius, padding: editor.gap, gap,
                    }]}>
                        <View style={{ height: editor.line, backgroundColor: c.ink }} />
                        <View style={{ height: editor.line, width: '70%', backgroundColor: c.sub }} />
                    </View>
                </View>
                <View style={[s.row, { gap, paddingLeft: editor.icon + gap }]}>
                    <Icon name="Connections" size={editor.inset} color={c.live} />
                    <View style={{ height: editor.line, width: '50%', backgroundColor: c.delegation ?? c.ink }} />
                </View>
                <View style={[s.row, {
                    backgroundColor: c.panel, borderRadius: radius, borderWidth: editor.hairline,
                    borderColor: c.edge, paddingHorizontal: gap, gap,
                }]}>
                    <Icon name="Plus" size={editor.inset} color={c.sub} />
                    <View style={s.fill} />
                    <Icon name="Send" size={editor.compact} color={c.intent} />
                </View>
            </View>
        </Theme.Provider>
    )
}
