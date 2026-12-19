import React, { useEffect, useMemo, useState } from 'react'
import { AccessibilityInfo, AppState, Image, View } from 'react-native'
import { sample, sequence, type Sheet, type Pose } from './poses'

type Props = { sheet: Sheet; pose: Pose; uri: string; size: number; fallback: React.ReactNode }
export default function Sprite({ sheet, pose, uri, size, fallback }: Props) {
    const [image, set] = useState<{ width: number; height: number; uri: string }>()
    const [paused, pause] = useState(true),
        [reduced, reduce] = useState(true)
    const [time, tick] = useState(0)
    useEffect(() => {
        let active = true
        Image.getSize(
            uri,
            (width, height) => {
                if (active) set({ width, height, uri })
            },
            () => {
                if (active) set(undefined)
            },
        )
        AccessibilityInfo.isReduceMotionEnabled().then((v) => {
            if (active) reduce(v)
        })
        pause(AppState.currentState !== 'active')
        const a = AccessibilityInfo.addEventListener('reduceMotionChanged', reduce)
        const b = AppState.addEventListener('change', (v) => pause(v !== 'active'))
        return () => {
            active = false
            a.remove()
            b.remove()
        }
    }, [uri])
    const columns = image ? Math.floor(image.width / sheet.frameWidth) : 0
    const rows = image ? Math.floor(image.height / sheet.frameHeight) : 0
    const selected = useMemo(
        () =>
            columns > 0 && rows > 0 && Number.isSafeInteger(columns * rows)
                ? sequence(sheet, pose, columns, rows)
                : null,
        [sheet, pose, columns, rows],
    )
    const play = !!selected?.loop && !paused && !reduced && size >= 24
    useEffect(() => {
        tick(0)
        if (!play) return
        let start: number | undefined,
            previous = 0,
            handle = 0
        function step(at: number) {
            start ??= at
            if (at - previous >= 40) {
                previous = at
                tick(at - start)
            }
            handle = requestAnimationFrame(step)
        }
        handle = requestAnimationFrame(step)
        return () => cancelAnimationFrame(handle)
    }, [play, selected])
    if (!selected || image?.uri !== uri) return <>{fallback}</>
    const frame = sample(
        selected.frames,
        play ? time : pose === 'Failed' ? Number.MAX_SAFE_INTEGER : 0,
        play,
    )
    const scale = size / Math.max(sheet.frameWidth, sheet.frameHeight)
    const width = sheet.frameWidth * scale,
        height = sheet.frameHeight * scale
    return (
        <View
            style={{
                width,
                height,
                overflow: 'hidden',
                transformOrigin: 'bottom center',
                transform: [
                    { translateX: width * frame.x },
                    { translateY: height * frame.y },
                    { rotate: frame.turn + 'deg' },
                    { scale: frame.zoom },
                ],
            }}
        >
            <Image
                accessible={false}
                source={{ uri }}
                resizeMode="stretch"
                style={{
                    width: image.width * scale,
                    height: image.height * scale,
                    left: -(frame.frame % columns) * width,
                    top: -Math.floor(frame.frame / columns) * height,
                }}
            />
        </View>
    )
}
