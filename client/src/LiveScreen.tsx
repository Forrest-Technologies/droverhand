import React, { useEffect, useState } from 'react'
import { Image, View } from 'react-native'
import type { Request } from './client'
import { picturedTool, pictureWaits, pilotEvery, pilotSlowest, screenStep, type LiveTool, type ScreenPicture } from './screenSteps'
import { layout, useTheme } from './theme'
import { T, s } from './ui'

/** What the bot sees and does on the person's own computer, for someone who is not in front of it. */
export default function LiveScreen({ tools, request, heading, paused }: {
    tools: LiveTool[]
    request: Request
    /** The words already shown above, which are not repeated under the picture. */
    heading?: string
    /** While nobody can see the conversation, nothing is asked for. */
    paused?: boolean
}) {
    const c = useTheme()
    const [shown, show] = useState<{ picture: ScreenPicture; step: string; call: string }>()
    const tool = picturedTool(tools)
    const call = tool?.toolCallId
    const going = tool?.state === 'running'
    const step = tool && screenStep(tool.toolName, tool.arguments)

    useEffect(() => {
        if (!call || !step || paused) return
        let stopped = false
        let timer: ReturnType<typeof setTimeout> | undefined
        let last: string | undefined
        let every: number = pilotEvery
        let failures = 0
        let missing = 0
        async function read(turn: number) {
            let picture: ScreenPicture | null = null
            try {
                picture = await request<ScreenPicture | null>('computerScreen', { call })
                failures = 0
                missing = picture ? 0 : missing + 1
            } catch {
                failures++
            }
            if (stopped) return
            if (picture) show({ picture, step: step!, call: call! })
            every = picture && picture.uri !== last ? pilotEvery : Math.min(every * 2, pilotSlowest)
            last = picture?.uri ?? last
            // One lost answer is nothing. A server that keeps refusing is not asked again.
            const wait = failures > 2 ? undefined : going ? every : picture ? undefined : pictureWaits[turn]
            if (wait) timer = setTimeout(() => void read(turn + 1), wait)
            // An older picture must not pass for this step. Between two steps of a plan there is none for a moment.
            if (!picture && !wait) show(undefined)
            else if (missing > 1) show(now => now?.call === call ? undefined : now)
        }
        void read(0)
        return () => {
            stopped = true
            clearTimeout(timer)
        }
    }, [call, step, going, paused])

    if (!shown) return null
    const { picture } = shown
    const shape = picture.width / picture.height
    return (
        <View style={s.group}>
            <Image source={{ uri: picture.uri }} accessible accessibilityLabel={`Picture of the screen after this step: ${shown.step}`}
                resizeMode="contain"
                style={{ width: '100%', maxWidth: Math.min(picture.width, layout.inspector, layout.entry * shape), aspectRatio: shape,
                    borderRadius: layout.control, borderWidth: layout.line, borderColor: c.line, backgroundColor: c.card }} />
            {shown.step !== heading && <T kind="sub">{shown.step}</T>}
        </View>
    )
}
