// Host file operations for chat attachments. Screens never see a picker ticket
// or a file handle; the transport asks the host, then calls the handler.

import type { Params } from './client.ts'
import { attachmentReadBytes, type ScopedFileHandle } from './attachmentBounds.ts'

export type HostPickedFile = ScopedFileHandle

export type HostPickResult = HostPickedFile | { problem: string } | null

export type HostFileOperations = {
    pick(request: {
        ticket?: number
        purpose: 'attachment' | 'portrait' | 'project'
        onThumbnail?: (uri: string) => void
    }): Promise<HostPickResult>
    /** Resolves to false when the person cancels a save dialog. */
    save?(file: { name: string | null; contentType: string; bytes: Uint8Array }): Promise<void | false>
}

export function isFileHandle(value: unknown): value is ScopedFileHandle {
    if (!value || typeof value !== 'object') return false
    const handle = value as ScopedFileHandle
    return (
        typeof handle.localId === 'string' &&
        handle.localId.length > 0 &&
        typeof handle.name === 'string' &&
        typeof handle.size === 'number' &&
        typeof handle.read === 'function' &&
        typeof handle.release === 'function'
    )
}

export function isPickProblem(value: unknown): value is { problem: string } {
    return !!value && typeof value === 'object' && typeof (value as { problem?: unknown }).problem === 'string' && !isFileHandle(value)
}

/** Resolves the screen's attach args to a host handle. A cancelled picker is null. */
export async function resolveAttachmentHandle(
    files: HostFileOperations | undefined,
    args: Params,
    checkScope?: () => void,
): Promise<HostPickResult> {
    if (isFileHandle(args.handle)) return args.handle
    if (!files?.pick) throw new Error('Choose a file first.')
    const ticket = typeof args.ticket === 'number' && Number.isSafeInteger(args.ticket) ? args.ticket : undefined
    const preview = args.onThumbnail
    if (ticket === undefined || typeof preview !== 'function') return files.pick({ ticket, purpose: 'attachment' })

    let thumbnail: string | undefined
    const picked = await files.pick({
        ticket,
        purpose: 'attachment',
        onThumbnail(uri) { thumbnail = uri },
    })
    if (!isFileHandle(picked)) return picked
    // The picker may outlive the session. Publish a preview only after checking the owner.
    try {
        checkScope?.()
        if (thumbnail) preview(thumbnail)
        return picked
    } catch (error) {
        await picked.release()
        throw error
    }
}

/** In-memory handle for tests and hosts that already hold the bytes. */
export function bytesHandle(input: {
    localId?: string
    name: string
    bytes: Uint8Array
    size?: number
    contentType?: string
    width?: number
    height?: number
}): HostPickedFile {
    const bytes = input.bytes
    let released = false
    return {
        localId: input.localId ?? 'local-bytes',
        name: input.name,
        size: input.size ?? bytes.byteLength,
        contentType: input.contentType,
        width: input.width,
        height: input.height,
        async *read(signal: AbortSignal) {
            if (released) throw new Error('The file is no longer available.')
            if (signal.aborted) throw abortError()
            for (let offset = 0; offset < bytes.byteLength; offset += attachmentReadBytes) {
                if (released) throw new Error('The file is no longer available.')
                if (signal.aborted) throw abortError()
                yield bytes.slice(offset, offset + attachmentReadBytes)
            }
        },
        release() {
            released = true
        },
    }
}

function abortError(): Error {
    const error = new Error('The upload was cancelled.')
    error.name = 'AbortError'
    return error
}
