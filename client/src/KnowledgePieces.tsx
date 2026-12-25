// The small parts that the knowledge screens share.
import React, { useRef, useState } from 'react'
import { Keyboard, Platform, Pressable, SafeAreaView, ScrollView, StyleSheet, Text, View, useWindowDimensions } from 'react-native'
import { focusMenuItem, revealFocus } from './findPlatform'
import { isTouchKeyboardPlatform } from './chatScroll'
import { useServiceAction } from './ServiceScreen'
import { Modal } from './Modal'
import { ScreenModal, useDismissal } from './ScreenNavigation'
import { cardLayout, knowledgeLayout, layout, useTheme } from './theme'
import { Button, Icon, T, s } from './ui'

type Node = React.ComponentRef<typeof View>

/** A heading that can take the focus after the thing it names has changed. */
export function Heading({ level, kind, ref, children }: {
    level: 1 | 2
    kind: 'title' | 'chatName' | 'name'
    ref?: React.Ref<React.ComponentRef<typeof Text>>
    children: string
}) {
    const c = useTheme()
    return (
        <Text ref={ref} accessibilityRole="header" aria-level={level} {...(Platform.OS === 'web' ? { tabIndex: -1 as const } : {})}
            style={[s[kind], { color: c.ink, outlineColor: c.sub, flexShrink: 1 }]}>{children}</Text>
    )
}

export function Badge({ children, color }: { children: string; color?: string }) {
    const c = useTheme()
    return (
        <View style={{ backgroundColor: c.over, borderRadius: cardLayout.radius, paddingHorizontal: layout.gap,
            paddingVertical: layout.tiny, alignSelf: 'flex-start' }}>
            <Text style={[s.sub, { fontWeight: '500', color: color ?? c.sub }]}>{children}</Text>
        </View>
    )
}

export type Action = { title: string; press: () => void }

/** A place with nothing to show: what it is, why, and the one thing to do next. */
export function Empty({ title, cause, action }: { title: string; cause: string; action?: Action }) {
    return (
        <View style={[s.page, { alignItems: 'flex-start' }]}>
            <Heading level={2} kind="chatName">{title}</Heading>
            <T>{cause}</T>
            {action && <Button {...action} primary />}
        </View>
    )
}

export type Said = { text: string; problem?: boolean; undo?: () => void }

/** The outcome of the last action. It stays until the next one or until a person closes it. */
export function Outcome({ said, busy, close }: { said?: Said; busy: boolean; close: () => void }) {
    const c = useTheme()
    return (
        <View accessibilityLiveRegion="polite">
            {said && <View style={[s.row, { flexWrap: 'wrap', backgroundColor: c.card, borderTopWidth: layout.line, borderColor: c.line,
                paddingLeft: layout.space, paddingRight: layout.small }]}>
                <View style={{ flexGrow: 1, maxWidth: '100%', paddingVertical: layout.gap }}>
                    <T color={said.problem ? c.error : undefined}>{said.text}</T>
                </View>
                <View style={[s.row, { marginLeft: 'auto' }]}>
                    {said.undo && <Button title="Undo" disabled={busy} press={said.undo} />}
                    <Button title="Close this message" icon="×" press={close} />
                </View>
            </View>}
        </View>
    )
}

/** Runs one change at a time and says how it went. */
export function useOutcome() {
    const [said, say] = useState<Said>()
    const { busy, run } = useServiceAction()
    function act<Result>(send: () => Promise<Result>, accept: (value: Result) => void, words: (reason: unknown) => string) {
        void run(' ', send, accept, reason => {
            say({ text: words(reason), problem: true })
            return ''
        })
    }
    return { said, say, busy, act }
}

/** A list that floats over the screen beside the button that opened it. */
export function Floating({ title, button, style, active, start, children, trigger: external }: {
    title: string
    button: React.ReactNode
    active?: boolean
    trigger?: React.RefObject<Node | null>
    style?: React.ComponentProps<typeof Button>['style']
    /** Lines the list up with the start of the button. The end is the default. */
    start?: boolean
    children: (close: () => void) => React.ReactNode
}) {
    const local = useRef<Node>(null)
    const trigger = external ?? local
    const window = useWindowDimensions()
    const [at, place] = useState<{ x: number; y: number; width: number; height: number }>()
    const open = !!at
    // Focus may move during measurement. Give the browser modal the right
    // return point before its focus trap mounts, without stealing focus on resize.
    React.useLayoutEffect(() => {
        if (open && Platform.OS === 'web') trigger.current?.focus()
    }, [open, trigger])
    React.useLayoutEffect(() => {
        if (!open) return
        trigger.current?.measureInWindow((x, y, width, height) =>
            place(current => current && { x, y, width, height }))
    }, [open, window.width, window.height, trigger])
    return <>
        <Button ref={trigger} title={title} active={active} expanded={!!at} style={style}
            press={() => {
                if (isTouchKeyboardPlatform(Platform.OS, Platform.OS === 'ios' ? Platform.isMacCatalyst : false))
                    Keyboard.dismiss()
                trigger.current?.measureInWindow((x, y, width, height) => place({ x, y, width, height }))
            }}>
            {button}
        </Button>
        {at && <Overlay title={title} at={at} start={start} close={() => place(undefined)}>{children}</Overlay>}
    </>
}

function Overlay({ title, at, start, close, children }: {
    title: string
    at: { x: number; y: number; width: number; height: number }
    start?: boolean
    close: () => void
    children: (close: () => void) => React.ReactNode
}) {
    const c = useTheme()
    const window = useWindowDimensions()
    useDismissal(close)
    const list = useRef<React.ComponentRef<typeof ScrollView>>(null)
    const width = Math.min(Math.max(start ? at.width : 0, knowledgeLayout.menu), window.width - 2 * layout.inset)
    const left = Math.min(Math.max(start ? at.x : at.x + at.width - width, layout.inset), window.width - layout.inset - width)
    const below = at.y + at.height + layout.small
    const room = window.height - below - layout.inset
    // A Windows dialog is a window of its own, so a place in this window means nothing in it.
    const place = Platform.OS === 'windows' ? { left: 0, right: 0, top: 0, maxHeight: '100%' as const }
        : room >= at.y ? { left, width, top: below, maxHeight: room }
        : { left, width, bottom: window.height - at.y + layout.small, maxHeight: at.y - layout.inset }
    return (
        <Modal visible transparent accessibilityLabel={title} onRequestClose={close}
            supportedOrientations={['portrait', 'landscape']}>
            <View style={[{ position: 'absolute', backgroundColor: c.panel, borderColor: c.edge, borderWidth: layout.line,
                borderRadius: layout.card, overflow: 'hidden', zIndex: 1 }, place]}>
                <ScrollView ref={list} onLayout={() => revealFocus(list.current)}
                    onFocus={() => focusMenuItem(list.current)}
                    keyboardShouldPersistTaps="handled" contentContainerStyle={{ padding: layout.small }}>
                    {children(close)}
                </ScrollView>
            </View>
            {/* The browser's reverse focus trap can focus even a button with tabIndex -1. */}
            {Platform.OS === 'web'
                ? <View aria-hidden style={StyleSheet.absoluteFill}
                    onStartShouldSetResponder={() => true} onResponderRelease={close} />
                : <Pressable aria-hidden accessible={false} onPress={close} style={StyleSheet.absoluteFill} />}
        </Modal>
    )
}

type Mark = React.ComponentProps<typeof Icon>['name']
export type MenuItem = { title: string; mark: Mark; press: () => void; danger?: boolean; disabled?: boolean; active?: boolean }

const line = [s.row, { justifyContent: 'flex-start' as const, minHeight: layout.target, paddingHorizontal: layout.gap }]

export function Menu({ title, items, mark = 'More', button, style, active, trigger }: {
    title: string
    items: MenuItem[]
    mark?: Mark
    button?: React.ReactNode
    style?: React.ComponentProps<typeof Button>['style']
    trigger?: React.RefObject<Node | null>
    active?: boolean
}) {
    const c = useTheme()
    return (
        <Floating trigger={trigger} title={title} active={active} style={style} button={button ?? <Icon name={mark} color={c.sub} />}>
            {close => items.map(({ title, mark, press, danger, disabled, active }) => (
                <View key={title} style={danger && items.length > 1 ? { borderTopWidth: layout.line, borderColor: c.line,
                    marginTop: layout.small, paddingTop: layout.small } : undefined}>
                    <Button title={title} active={active} disabled={disabled} style={line} press={() => {
                        close()
                        press()
                    }}>
                        <Icon name={mark} size={cardLayout.mark} color={danger ? c.error : c.sub} />
                        <View style={{ flexShrink: 1 }}><T color={danger ? c.error : undefined}>{title}</T></View>
                    </Button>
                </View>
            ))}
        </Floating>
    )
}

export type Choice = { id: string; name: string; detail?: string }

/** One choice out of a list, shown as a control a person picks from. */
export function Select({ title, value, choices, choose, last, disabled }: {
    title: string
    value?: string
    choices: Choice[]
    choose: (id: string) => void
    /** One action under the choices. */
    last?: Action
    disabled?: boolean
}) {
    const c = useTheme()
    const current = choices.find(choice => choice.id === value)
    const words = (choice?: Choice) => choice ? choice.name + (choice.detail ? ', ' + choice.detail : '') : 'None'
    if (disabled) return <View style={[s.item, { minHeight: layout.target }]}><T>{words(current)}</T></View>
    return (
        <Floating start title={title + ', ' + words(current)} style={[s.row, { justifyContent: 'flex-start', minHeight: layout.target,
            backgroundColor: c.card, borderWidth: layout.line, borderColor: c.edge, paddingHorizontal: layout.inset }]}
        button={<>
            <View style={{ flexShrink: 1, flexGrow: 1 }}>
                <T kind="name" one>{current?.name ?? 'None'}</T>
                {!!current?.detail && <T kind="sub" one>{current.detail}</T>}
            </View>
            <View style={{ transform: [{ rotate: '90deg' }] }}><Icon name="Next" color={c.sub} size={layout.smallIcon} /></View>
        </>}>
            {close => <>
                {choices.map(choice => (
                    <Button key={choice.id} title={words(choice)} active={choice.id === value} style={line} press={() => {
                        close()
                        choose(choice.id)
                    }}>
                        <View style={{ flexShrink: 1 }}>
                            <T kind="name" lines={2}>{choice.name}</T>
                            {!!choice.detail && <T kind="sub">{choice.detail}</T>}
                        </View>
                    </Button>
                ))}
                {last && <View style={{ borderTopWidth: layout.line, borderColor: c.line, marginTop: layout.small, paddingTop: layout.small }}>
                    <Button title={last.title} style={line} press={() => {
                        close()
                        last.press()
                    }}>
                        <Icon name="Plus" size={cardLayout.mark} color={c.sub} />
                        <View style={{ flexShrink: 1 }}><T>{last.title}</T></View>
                    </Button>
                </View>}
            </>}
        </Floating>
    )
}

/** A task beside the screen it belongs to: the whole screen on a phone, a side panel elsewhere. */
export function Sheet({ title, close, busy, footer, children }: {
    title: string
    close: () => void
    busy?: boolean
    footer?: React.ReactNode
    children: React.ReactNode
}) {
    const c = useTheme()
    return (
        <ScreenModal visible animationType="none" presentationStyle="pageSheet" accessibilityLabel={title}
            supportedOrientations={['portrait', 'landscape']} onRequestClose={() => { if (!busy) close() }}>
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                <View style={[s.bar, { borderColor: c.line }]}>
                    <View style={s.fill}><Heading level={2} kind="chatName">{title}</Heading></View>
                    <Button title={'Close ' + title.toLowerCase()} icon="×" disabled={busy} press={close} />
                </View>
                {children}
                {footer}
            </SafeAreaView>
        </ScreenModal>
    )
}
