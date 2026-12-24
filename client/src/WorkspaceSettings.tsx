import { ScreenModal, useSettings } from './ScreenNavigation'
import React, { useRef } from 'react'
import { SafeAreaView, ScrollView, View } from 'react-native'
import type { Request } from './client'
import { useTheme } from './theme'
import { Button, Row, T, s } from './ui'
import SystemStatus from './SystemStatusPanel'
import SpaceFallbacks from './SpaceFallbacks'
import type { Guard } from './useEditorExit'

export default function WorkspaceSettings({ request, manage, space }: {
    request: Request
    manage: boolean
    space: string
}) {
    const c = useTheme()
    const { panel: selected, choose: show } = useSettings()
    const panel = selected === 'Status' || selected === 'Fallback models' ? selected : undefined
    const guard: Guard = useRef(null)
    const close = () => show(undefined)
    function leave() {
        if (guard.current) guard.current(close)
        else close()
    }
    return (
        <>
            <Row title="Status" detail={manage ? 'Health checks and server policy' : 'Server policy'}
                press={() => show('Status')} />
            <Row title="Fallback models" detail={'Default order for ' + space}
                press={() => show('Fallback models')} />
            {panel && (
                <ScreenModal visible accessibilityLabel={panel} onRequestClose={leave}>
                    <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                        <View style={[s.bar, { borderColor: c.line }]}>
                            <Button title={'Close ' + panel.toLowerCase()} icon="×" press={leave} />
                            <View style={s.fill}>
                                <T kind="name">{panel}</T>
                                <T one kind="sub">{space}</T>
                            </View>
                        </View>
                        {panel === 'Status' ? (
                            <ScrollView contentContainerStyle={[s.page, c.settings?.page]} keyboardShouldPersistTaps="handled">
                                <SystemStatus {...{ request, manage }} />
                            </ScrollView>
                        ) : <SpaceFallbacks {...{ request, manage, guard }} />}
                    </SafeAreaView>
                </ScreenModal>
            )}
        </>
    )
}
