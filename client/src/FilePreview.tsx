import { Pending } from './Feedback'
import React, { useState, useEffect, useRef } from 'react'
import { AccessibilityInfo, Animated, Easing, Image, Platform, ScrollView, View } from 'react-native'
import type { Request, StoredFile } from './client'
import type { NativePreview, PdfPage } from './attachmentBounds'
import HtmlPreview from './HtmlPreview'
import { bytes } from './project'
import { Button, Problem, T, s } from './ui'
import { editor, feedback, previewImageHeight, useTheme } from './theme'

type Props = {
    file: StoredFile
    request: Request
    project?: string
    close: () => void
    actions?: React.ReactNode
}

export default function FilePreview(props: Props) {
    return <Viewer key={props.file.id} {...props} />
}

function Viewer({ file, request, project, close, actions }: Props) {
    const c = useTheme()
    const html = file.contentType.split(';')[0].trim().toLowerCase() === 'text/html'
    const [contents, set] = useState<NativePreview>()
    const [error, setError] = useState(false)
    const [retry, reload] = useState(0)
    const [saving, setSaving] = useState<'fetching' | 'writing'>()
    const [status, setStatus] = useState('')
    const [saveFailed, setSaveFailed] = useState(false)
    const active = useRef<AbortController | null>(null)
    const back = useRef<React.ComponentRef<typeof View>>(null)
    useEffect(() => {
        if (!project) back.current?.focus()
        return () => active.current?.abort()
    }, [project])
    useEffect(() => {
        if (html) return
        const controller = new AbortController()
        const signal = controller.signal
        setError(false)
        set(undefined)
        request<NativePreview>('preview', { file: file.id, project, kind: file.kind, signal })
            .then(result => {
                if (!signal.aborted) set(result)
            })
            .catch(() => {
                if (!signal.aborted) setError(true)
            })
        return () => controller.abort()
    }, [file.id, file.kind, project, html, retry, request])

    async function save() {
        if (active.current) return
        const controller = new AbortController()
        active.current = controller
        setSaving('fetching')
        setStatus('')
        setSaveFailed(false)
        try {
            const receipt = await request<{ fileId: string } | null>('saveAttachment', {
                file: file.id, name: file.name, signal: controller.signal,
            }, event => {
                if (!controller.signal.aborted && 'kind' in event && event.kind === 'saving') setSaving('writing')
            })
            if (controller.signal.aborted) return
            if (receipt === null) {
                setStatus('Save cancelled.')
                return
            }
            if (receipt?.fileId !== file.id) throw new Error()
            setStatus(Platform.OS === 'web' ? 'Download started.' : 'Saved on this device.')
        } catch {
            if (controller.signal.aborted) return
            setSaveFailed(true)
            setStatus('Couldn’t save this file. Try saving again.')
        } finally {
            if (active.current === controller) {
                active.current = null
                setSaving(undefined)
            }
        }
    }

    function cancel() {
        active.current?.abort()
        active.current = null
        setSaving(undefined)
        setStatus('Save cancelled.')
    }

    return (
        <View style={s.fill}>
            <View style={[s.bar, { borderColor: c.line }]}>
                <Button ref={back} title="Close file" icon="‹" press={close} />
                <View style={s.fill}>
                    <T kind="name" select lines={2}>{file.name}</T>
                    <T kind="sub" one>{bytes(file.size)}</T>
                </View>
                {!project && (
                    <Button
                        title={saving === 'fetching' ? 'Cancel save' : 'Save file'}
                        press={saving ? cancel : save}
                        disabled={saving === 'writing'}
                        style={{ backgroundColor: c.card }}
                    />
                )}
            </View>
            <ScrollView contentContainerStyle={[s.page, (typeof contents === 'string' || !!contents?.pages) && s.workspace]}>
                {(!!status || !!saving) && (
                    <View accessibilityRole={saveFailed ? 'alert' : undefined} accessibilityLiveRegion="polite">
                        <T kind="sub" color={saveFailed ? c.error : c.sub}>{saving ? 'Saving file…' : status}</T>
                    </View>
                )}
                {actions}
                {html ? (
                    <HtmlPreview file={file.id} request={request} />
                ) : (error || contents === null) && project ? (
                    <T>A preview isn’t available. Download the file to open it.</T>
                ) : error ? (
                    <Problem text="Couldn’t load the preview. Try again or save the file." retry={() => reload(v => v + 1)} />
                ) : contents === undefined ? (
                    <Pending>Loading preview…</Pending>
                ) : !contents ? (
                    <T>{file.contentType === 'application/pdf'
                        ? 'This PDF can’t be previewed. Save the file to open it.'
                        : 'A preview isn’t available. Save the file to open it.'}</T>
                ) : typeof contents === 'string' ? (
                    <Picture uri={contents} label={file.caption || file.name}
                        aspectRatio={file.width && file.height ? file.width / file.height : 1} />
                ) : contents.pages ? (
                    <Pdf pages={contents.pages} />
                ) : (
                    <>
                        {contents.cut && <T kind="sub">Showing the first 32,768 characters.</T>}
                        <T select>{contents.text || 'This file is empty.'}</T>
                    </>
                )}
            </ScrollView>
        </View>
    )
}

function Pdf({ pages }: { pages: PdfPage[] }) {
    const [index, change] = useState(0)
    const start = useRef<{ x: number; y: number } | null>(null)
    const offset = useRef(new Animated.Value(0)).current
    const reduced = useRef(true)
    useEffect(() => {
        let initial = true
        function update(reduce: boolean) {
            initial = false
            reduced.current = reduce
            if (reduce) offset.setValue(0)
        }
        const listener = AccessibilityInfo.addEventListener('reduceMotionChanged', update)
        AccessibilityInfo.isReduceMotionEnabled().then(value => { if (initial) update(value) })
        return () => {
            initial = false
            listener.remove()
            offset.stopAnimation()
        }
    }, [offset])
    function turn(direction: number) {
        const next = index + direction
        if (next < 0 || next >= pages.length) return
        change(next)
        if (reduced.current) return
        offset.setValue(direction * editor.gap)
        Animated.timing(offset, {
            toValue: 0,
            duration: feedback.step,
            easing: Easing.bezier(...feedback.curve),
            useNativeDriver: Platform.OS !== 'web',
        }).start()
    }
    const page = pages[index]
    const label = 'Page ' + (index + 1) + ' of ' + pages.length
    return (
        <>
            <View style={s.row}>
                {pages.length > 1 && (
                    <Button title="Previous page" icon="‹" disabled={!index} press={() => turn(-1)} />
                )}
                <View style={[s.fill, s.center, { minHeight: editor.target,
                    ...(Platform.OS === 'web' && { touchAction: 'pan-y pinch-zoom' }),
                }]} accessibilityLiveRegion="polite"
                    onTouchStart={({ nativeEvent: event }) => {
                        const touch = event.touches[0]
                        start.current = event.touches.length === 1 ? { x: touch.pageX, y: touch.pageY } : null
                    }}
                    onTouchCancel={() => { start.current = null }}
                    onTouchEnd={({ nativeEvent: event }) => {
                        const from = start.current
                        start.current = null
                        const touch = event.changedTouches[0]
                        if (!from || !touch || event.touches.length) return
                        const dx = touch.pageX - from.x
                        const dy = touch.pageY - from.y
                        if (Math.abs(dx) >= feedback.swipe && Math.abs(dx) > feedback.directionBias * Math.abs(dy))
                            turn(dx < 0 ? 1 : -1)
                    }}>
                    <Animated.View style={{ transform: [{ translateX: offset }] }}>
                        <T kind="name" center>{label}</T>
                    </Animated.View>
                    {pages.length > 1 && Platform.OS !== 'web' && <T kind="sub" center>Swipe here to turn</T>}
                </View>
                {pages.length > 1 && (
                    <Button title="Next page" icon="›" disabled={index === pages.length - 1} press={() => turn(1)} />
                )}
            </View>
            {page.image && <Picture key={index} uri={page.image} label={label} aspectRatio={page.aspectRatio} />}
            {!!page.text && <T select>{page.text}</T>}
            {!page.image && !page.text && <T>This page has no preview. Save the file to read the original.</T>}
        </>
    )
}

function Picture({ uri, label, aspectRatio }: { uri: string; label: string; aspectRatio?: number }) {
    const [failed, fail] = useState(false)
    if (failed) return <T>Couldn’t display the picture. Save the file to open it.</T>
    return (
        <Image source={{ uri }} resizeMode="contain" accessible accessibilityLabel={label} onError={() => fail(true)}
            style={{ width: '100%', aspectRatio, maxHeight: previewImageHeight }} />
    )
}
