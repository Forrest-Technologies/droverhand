import React, { useEffect, useRef, useState } from 'react'
import { SafeAreaView, ScrollView, StyleSheet, useWindowDimensions, View } from 'react-native'
import { Modal } from './Modal'
import { failure, type Bot, type Request } from './client'
import type { BotNotifySetting } from './botNotifyHandlers'
import { sizeWords } from './attachmentBounds'
import { botFileMaxBytes, type BotExportReceipt, type BotImportPreview } from './botTransfer'
import { FocusTarget, Pending, Recovery } from './Feedback'
import { feedback, useTheme } from './theme'
import { Button, Problem, SettingSwitch, T, s } from './ui'

export function CrewDialog({ title, close, locked, cancelTitle, footer, children }: {
    title: string
    close: () => void
    locked?: boolean
    cancelTitle?: string
    footer?: React.ReactNode
    children: React.ReactNode
}) {
    const c = useTheme()
    const { height, fontScale } = useWindowDimensions()
    const pinned = !!footer && height / fontScale >= feedback.footerRoom
    return (
        <Modal visible transparent accessibilityLabel={title} supportedOrientations={['portrait', 'landscape']}
            onRequestClose={() => { if (!locked) close() }}>
            <View style={[StyleSheet.absoluteFill, s.muted, { backgroundColor: c.base }]} />
            <SafeAreaView style={s.fill}>
                <View style={[s.fill, s.inset, s.center]}>
                    <View accessibilityViewIsModal style={[s.dialog, {
                        flexShrink: 1, backgroundColor: c.panel, borderColor: c.line, borderRadius: s.panel.borderRadius,
                    }]}>
                        <View style={[s.bar, { borderColor: c.line }]}>
                            <View style={s.fill}><T kind="chatName">{title}</T></View>
                            <Button title={cancelTitle ?? 'Close ' + title.toLowerCase()} icon={cancelTitle ? undefined : '×'}
                                disabled={locked} press={close} />
                        </View>
                        <ScrollView keyboardShouldPersistTaps="handled" automaticallyAdjustKeyboardInsets
                            contentContainerStyle={s.inset}>
                            {children}
                            {!pinned && footer}
                        </ScrollView>
                        {pinned && (
                            <View style={[s.inset, { borderTopColor: c.line, borderTopWidth: s.bar.borderBottomWidth }]}>
                                {footer}
                            </View>
                        )}
                    </View>
                </View>
            </SafeAreaView>
        </Modal>
    )
}

export function ImportBot({ space, request, close, reload, edit, connections }: {
    space: string
    request: Request
    close: () => void
    reload: () => void
    edit: (bot: Bot) => void
    connections: () => void
}) {
    const c = useTheme()
    const [review, preview] = useState<BotImportPreview>()
    const [error, report] = useState('')
    const [pending, wait] = useState<'reading' | 'importing'>()
    const active = useRef(true)
    useEffect(() => {
        active.current = true
        return () => { active.current = false }
    }, [])
    async function pick() {
        if (pending) return
        wait('reading')
        report('')
        preview(undefined)
        try {
            preview(await request<BotImportPreview | null>('previewBotImport', { source: 'file' }) ?? undefined)
        } catch (error) {
            report(failure(error))
        } finally {
            wait(undefined)
        }
    }
    async function confirm() {
        if (pending || !review?.canImport) return
        wait('importing')
        preview(undefined)
        try {
            const bot = await request<Bot>('importBot', { reviewId: review.reviewId, confirmed: true })
            if (!active.current) return
            edit(bot)
            reload()
        } catch (error) {
            if (!active.current) return
            report(failure(error) + ' Check Crew before importing again.')
            reload()
        } finally {
            wait(undefined)
        }
    }
    return (
        <CrewDialog title="Import bot" close={close} locked={pending === 'importing'}>
            {pending ? (
                <T>{pending === 'reading' ? 'Reading bot file…' : 'Importing paused bot…'}</T>
            ) : review ? (
                <>
                    <View style={s.group}>
                        <T kind="sub" one>{review.fileName}</T>
                        <T kind="title">{review.name}</T>
                        {!!review.description && <T select>{review.description}</T>}
                    </View>
                    <T kind="name">Instructions</T>
                    {!!review.hiddenCharacters && (
                        <T color={c.error}>
                            {review.hiddenCharacters === 1 ? '1 hidden character' : review.hiddenCharacters + ' hidden characters'}
                            {' '}shown in brackets. The original characters stay in the instructions.
                        </T>
                    )}
                    <View style={[s.panel, { backgroundColor: c.card }]}>
                        <T select>{review.instructions || 'No instructions in this file.'}</T>
                    </View>
                    {review.canImport ? (
                        <>
                            <View style={s.group}>
                                <T kind="name">Model in {space}</T>
                                <T>{review.modelConnection}</T>
                                <T kind="mono" one>{review.model}</T>
                            </View>
                            <T>This bot starts paused. Only import instructions you trust.</T>
                            <Button primary title="Import paused bot" press={confirm} />
                        </>
                    ) : (
                        <>
                            <T>Connect a model in {space} before importing this file.</T>
                            <Button primary title="Open connections" press={() => {
                                close()
                                connections()
                            }} />
                        </>
                    )}
                    <Button title="Choose another file" press={pick} />
                </>
            ) : (
                <>
                    <T>Choose a bot file to review its instructions and model before adding it to {space}.</T>
                    <T kind="sub">DroverHand JSON file, up to {sizeWords(botFileMaxBytes)}</T>
                    {!!error && <Problem text={error} />}
                    <Button primary title="Choose bot file" press={pick} />
                </>
            )}
        </CrewDialog>
    )
}

export function ExportBot({ bot, request, disabled }: { bot: Bot; request: Request; disabled: boolean }) {
    const [result, show] = useState('')
    const [error, report] = useState('')
    const [busy, wait] = useState(false)
    async function save() {
        if (disabled || busy) return
        wait(true)
        report('')
        show('')
        try {
            const saved = await request<BotExportReceipt>('exportBot', { bot: bot.id, handle: bot.handle })
            show(saved.receipt)
        } catch (error) {
            report(failure(error))
        } finally {
            wait(false)
        }
    }
    return (
        <View style={s.group} accessibilityLiveRegion="polite">
            <T kind="name">Bot file</T>
            <T kind="sub">Includes the saved name, description, instructions and suggested model. Check for private details before sharing.</T>
            <Button title={busy ? 'Exporting…' : 'Export bot'} disabled={disabled || busy} press={save} />
            {!!error && <Problem text={error} />}
            {!!result && <T>{result}</T>}
        </View>
    )
}

export function BotNotifications({ bot, request, close }: { bot: Bot; request: Request; close: () => void }) {
    const [value, show] = useState<boolean>()
    const [error, report] = useState('')
    const [saving, wait] = useState(false)
    const [attempt, retry] = useState(0)
    useEffect(() => {
        let current = true
        report('')
        request<BotNotifySetting>('botNotify', { bot: bot.id }).then(
            setting => { if (current) show(setting.notifies) },
            error => { if (current) report(failure(error)) },
        )
        return () => { current = false }
    }, [bot.id, request, attempt])
    async function change(notifies: boolean) {
        if (saving || value === undefined) return
        wait(true)
        try {
            const result = await request<BotNotifySetting>('setBotNotify', { bot: bot.id, notifies })
            show(result.notifies)
        } catch (error) {
            show(undefined)
            report(failure(error))
        } finally {
            wait(false)
        }
    }
    const name = <T kind="name">{bot.name}</T>
    return (
        <CrewDialog title="Bot notifications" close={close} locked={saving}>
            {attempt ? (
                <FocusTarget key={attempt} label={'Bot notifications for ' + bot.name}>{name}</FocusTarget>
            ) : name}
            <View accessibilityLiveRegion="polite">
                {error ? (
                    <Recovery text={error} action={{ title: 'Reload setting', press: () => retry(attempt + 1) }} />
                ) : value === undefined ? <Pending>Checking your preference…</Pending> : (
                    <View style={s.row}>
                        <View style={s.fill}>
                            <T>Notify me</T>
                            {saving ? <Pending>{value ? 'Muting…' : 'Unmuting…'}</Pending> : (
                                <T kind="sub">{value ? 'Allowed' : 'Muted'}</T>
                            )}
                        </View>
                        <SettingSwitch accessibilityLabel={'Notify me about ' + bot.name}
                            value={value} disabled={saving} onValueChange={change} />
                    </View>
                )}
            </View>
            {value !== undefined && (
                <T kind="sub">
                    Muting applies to your account on all devices. Unmuting keeps your device permissions unchanged.
                </T>
            )}
        </CrewDialog>
    )
}
