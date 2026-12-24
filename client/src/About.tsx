import { ScreenModal, WhenDrawn, useSettings } from './ScreenNavigation'
import React, { useEffect, useRef, useState } from 'react'
import { FlatList, Platform, SafeAreaView, ScrollView, View } from 'react-native'
import { movesFocus } from './Feedback'
import AppInstall from './AppInstall'
import { buildInfo, notices, platformName } from './deviceSettings'
import { noticeBlocks } from './noticeText'
import { useTheme } from './theme'
import { BrandMark, Button, Icon, Problem, Row, T, s } from './ui'

export default function About() {
    const { panel, choose } = useSettings()
    return (
        <>
            <Row
                title="About"
                detail={Platform.OS === 'web' ? 'Install, updates and notices' : 'Version and third-party notices'}
                press={() => choose('about')}
            />
            {panel === 'about' && <AboutScreen close={() => choose()} />}
        </>
    )
}

function AboutScreen({ close }: { close: () => void }) {
    const c = useTheme()
    const [reading, read] = useState(false)
    const [info, setInfo] = useState<Awaited<ReturnType<typeof buildInfo>> | null>()
    const [attempt, retry] = useState(0)
    const opener = useRef<React.ComponentRef<typeof View>>(null)
    useEffect(() => {
        let active = true
        setInfo(undefined)
        buildInfo().then(value => {
            if (active) setInfo(value.version && value.build ? value : null)
        }).catch(() => {
            if (active) setInfo(null)
        })
        return () => { active = false }
    }, [attempt])
    const wasReading = useRef(false)
    function restoreFocus() {
        // Before a subsequent key press can land on another control.
        if (movesFocus && wasReading.current && !reading) opener.current?.focus()
        wasReading.current = reading
    }
    function leave() {
        if (reading) read(false)
        else close()
    }
    const title = reading ? 'Third-party notices' : 'About'
    return (
        <ScreenModal visible accessibilityLabel={title} onRequestClose={leave}>
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                <View style={[s.bar, { borderColor: c.line }]}>
                    <Button title={reading ? 'Back to About' : 'Close About'} icon={reading ? '‹' : '×'} press={leave} />
                    <View style={s.fill}><T kind="name">{title}</T></View>
                </View>
                {reading ? <NoticeReader /> : (
                    <ScrollView contentContainerStyle={s.page}>
                        <View style={s.item}>
                            <BrandMark size={s.item.minHeight} />
                            <View style={s.fill}>
                                <T kind="title">DroverHand</T>
                                <T kind="sub">{platformName}</T>
                            </View>
                        </View>
                        <View style={[s.panel, { backgroundColor: c.panel }]}>
                            {info === undefined ? <T>Reading version…</T> : info === null ? (
                                <Problem text="Couldn’t read the app version and build." retry={() => retry(attempt + 1)} />
                            ) : (
                                <>
                                    <View style={s.row}>
                                        <View style={s.fill}><T>Version</T></View>
                                        <View style={{ flexShrink: 1 }}><T select>{info.version}</T></View>
                                    </View>
                                    <View style={s.row}>
                                        <View style={s.fill}><T>Build</T></View>
                                        <T select kind="mono">{info.build}</T>
                                    </View>
                                </>
                            )}
                        </View>
                        <AppInstall />
                        <Button ref={opener} title="Read third-party notices" style={s.item} press={() => read(true)}>
                            <View style={s.fill}><T kind="name" color={c.intent}>Read third-party notices</T></View>
                            <Icon name="Next" color={c.intent} />
                        </Button>
                        <View style={s.inset}>
                            <T kind="sub">Copyright 2026 The Drover Authors</T>
                            <T kind="sub">Apache License 2.0</T>
                        </View>
                    </ScrollView>
                )}
                <WhenDrawn run={restoreFocus} after={[reading]} />
            </SafeAreaView>
        </ScreenModal>
    )
}

function NoticeReader() {
    const [text, setText] = useState<string | null>()
    const [attempt, retry] = useState(0)
    const reader = useRef<React.ComponentRef<typeof View>>(null)
    useEffect(() => {
        let active = true
        setText(undefined)
        notices().then(value => {
            if (active) setText(value.trim() ? value : null)
        }).catch(() => {
            if (active) setText(null)
        })
        return () => { active = false }
    }, [attempt])
    useEffect(() => {
        if (text && Platform.OS === 'web') reader.current?.focus()
    }, [text])
    if (text && Platform.OS !== 'web') {
        return (
            <FlatList
                contentContainerStyle={s.page}
                data={noticeBlocks(text)}
                initialNumToRender={2}
                keyExtractor={(_, index) => String(index)}
                renderItem={({ item }) => <T select>{item}</T>}
            />
        )
    }
    return (
        <ScrollView contentContainerStyle={s.page}>
            {text === undefined ? <T>Loading third-party notices…</T> : text === null ? (
                <Problem text="Couldn’t read the third-party notices." retry={() => retry(attempt + 1)} />
            ) : (
                <View ref={reader} tabIndex={0}>
                    <T select>{text}</T>
                </View>
            )}
        </ScrollView>
    )
}
