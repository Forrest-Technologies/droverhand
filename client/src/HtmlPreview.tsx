import React from 'react'
import type { Request } from './client'
import { T } from './ui'

export type HtmlPreviewProps = { file: string; request: Request }

// Native hosts do not provide a credentialless, bridge-free viewer.
export default function HtmlPreview(_props: HtmlPreviewProps) {
    return <T>This device can’t preview HTML safely. Save the file to open it.</T>
}
