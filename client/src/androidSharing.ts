import { attachmentReadBytes } from './attachmentBounds.ts'
import { androidHandle, encodeBase64, type AndroidFilesNative } from './androidFiles.ts'
import type { PickedAndroidFile } from './bridge.android.ts'
import { maxShareBytes, type ShareHost } from './fileSharing.ts'

type ShareNative = {
    takeShare(accept: boolean): Promise<{ text: string; files: PickedAndroidFile[] } | null>
    cancelShareRead(): void
    resetShares(): void
    writeShare(name: string | null, chunk: string): Promise<void>
    showShare(type: string): Promise<void>
    cancelShare(): void
}

export function createAndroidSharing(
    native: ShareNative,
    files: AndroidFilesNative,
    events: { addListener(name: string, callback: () => void): { remove(): void } },
): ShareHost {
    return {
        listen(wake) {
            const listener = events.addListener('droverShare', wake)
            return () => listener.remove()
        },
        async take(accept) {
            const share = await native.takeShare(accept)
            if (!share) return null
            if (!accept) return { text: '', files: [] }
            return { text: share.text, files: share.files.map(file => androidHandle(files, file)) }
        },
        cancelRead: () => native.cancelShareRead(),
        reset: () => native.resetShares(),
        async send({ bytes, name, contentType }, signal) {
            if (signal.aborted || bytes.length > maxShareBytes) throw new Error()
            const cancel = () => native.cancelShare()
            signal.addEventListener('abort', cancel)
            try {
                let offset = 0
                do {
                    if (signal.aborted) throw new Error()
                    const chunk = bytes.subarray(offset, offset + attachmentReadBytes)
                    await native.writeShare(offset ? null : name || 'file', encodeBase64(chunk))
                    offset += chunk.length
                } while (offset < bytes.length)
                if (signal.aborted) throw new Error()
                await native.showShare(contentType)
            } catch (error) {
                if (!signal.aborted) cancel()
                throw error
            } finally {
                signal.removeEventListener('abort', cancel)
            }
        },
    }
}
