import React, { useState } from 'react'
import { ScrollView, View, useWindowDimensions } from 'react-native'
import { layout, useTheme } from './theme'
import { s } from './ui'

// Measure what remains after the workspace rail. Keep the content mounted
// when the rail, available window or user's text size changes.
export default function SectionPane({ tabs, children }: {
    tabs?: React.ReactNode
    children: React.ReactNode
}) {
    const c = useTheme()
    const { fontScale } = useWindowDimensions()
    const [width, measure] = useState(0)
    const split = !!tabs && (c.settings ? width >= c.settings.split : width / fontScale >= layout.split)
    return (
        <View onLayout={event => measure(event.nativeEvent.layout.width)}
            style={[s.fill, s.workspace, c.settings && { maxWidth: c.settings.workspace }, split && { flexDirection: 'row' }]}>
            {!!tabs && (
                <ScrollView keyboardShouldPersistTaps="handled"
                    style={split
                        ? { flexGrow: 0, flexShrink: 0, width: c.settings?.menu ?? layout.menu, backgroundColor: c.panel,
                            borderRightWidth: layout.line, borderColor: c.line }
                        : { flexGrow: 0, maxHeight: '42%' }}
                    contentContainerStyle={[
                        { padding: layout.inset, gap: layout.small },
                        !split && { flexDirection: 'row', flexWrap: 'wrap' },
                    ]}>
                    {tabs}
                </ScrollView>
            )}
            <View style={[s.fill, { width: '100%', alignSelf: split ? 'stretch' : 'center',
                maxWidth: c.settings?.workspace ?? layout.page }]}>{children}</View>
        </View>
    )
}
