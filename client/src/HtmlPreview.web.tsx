import React, { useEffect, useState } from 'react'
import type { IsolatedPreview } from './attachmentHandlers'
import type { HtmlPreviewProps } from './HtmlPreview'
import { documentSurface } from './theme'
import { Problem, T } from './ui'

const unavailable = 'This device can’t preview HTML safely. Save the file to open it.'
const failed = 'Couldn’t load the HTML preview. Try again or save the file.'

export default function HtmlPreview({ file, request }: HtmlPreviewProps) {
    const [address, setAddress] = useState('')
    const [problem, setProblem] = useState('')
    const [retry, reload] = useState(0)
    useEffect(() => {
        const frame = (globalThis as { HTMLIFrameElement?: { prototype: object } }).HTMLIFrameElement
        if (!frame || !('credentialless' in frame.prototype) || !('sandbox' in frame.prototype)) {
            setProblem(unavailable)
            return
        }
        let active = true
        let close: (() => void) | undefined
        setAddress('')
        setProblem('')
        request<IsolatedPreview>('openHtmlPreview', { file }).then(result => {
            if ('problem' in result) {
                if (active) setProblem('This server couldn’t provide an isolated HTML preview. Save the file to open it.')
                return
            }
            if (!active) return result.close()
            close = result.close
            setAddress(result.address)
        }).catch(() => {
            if (active) setProblem(failed)
        })
        return () => {
            active = false
            close?.()
        }
    }, [file, request, retry])

    if (problem === failed) return <Problem text={failed} retry={() => reload(value => value + 1)} />
    if (problem) return <T>{problem}</T>
    if (!address) return <T kind="sub">Loading preview…</T>
    return React.createElement('iframe', {
        title: 'Isolated HTML preview',
        sandbox: '',
        allow: '',
        credentialless: true,
        referrerPolicy: 'no-referrer',
        style: { ...documentSurface, width: '100%', border: 'none' },
        onError: () => setProblem(failed),
        src: address,
    })
}
