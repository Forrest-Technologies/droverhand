// The picture of a person's own computer that goes with one step of a bot. It is never kept: it can
// hold anything that was on the screen, and the server itself forgets it soon.

import type { AttachmentGateway } from './attachmentHandlers.ts'
import { isUuid } from './attachmentBounds.ts'
import type { ScreenPicture } from './screenSteps.ts'
import {
    ensurePictureScope,
    openPictureScope,
    pictureUri,
    readPictureBytes,
    refusePicture,
    sendPicture,
    spacePicturePath,
} from './picture.ts'

export const computerScreenActions = ['computerScreen'] as const

/** The server's own limit on a picture of a screen. */
const maxPictureBytes = 4 * 1024 * 1024

/** Null while there is no picture for that step. */
export async function readComputerScreen(
    gateway: AttachmentGateway,
    args: Record<string, unknown>,
): Promise<ScreenPicture | null> {
    const scope = openPictureScope(gateway, args)
    if (typeof args.call !== 'string' || !isUuid(args.call)) throw new Error('Choose a step first.')
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), gateway.timeoutMs ?? 100_000)
    try {
        const path = spacePicturePath(scope, `/connectors/screens/${encodeURIComponent(args.call)}?shown=true`)
        const response = await sendPicture(gateway, scope, 'GET', path, undefined, controller.signal, 'image/*')
        if (response.status === 404) return null
        if (!response.ok) throw await refusePicture(response)
        const picture = readPictureBytes(await response.bytes(maxPictureBytes, controller.signal))
        ensurePictureScope(gateway, scope)
        return picture && { uri: pictureUri(picture), width: picture.width, height: picture.height }
    } finally {
        clearTimeout(timer)
        controller.abort()
    }
}
