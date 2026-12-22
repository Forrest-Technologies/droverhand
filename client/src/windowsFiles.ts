// Windows host file operations. The native module lives in client/windows/app.

import { appleHandle, encodeBase64, type AppleFilesNative, type ApplePickedFile } from './appleFiles.ts'
import type { HostFileOperations } from './attachmentHost.ts'

export type WindowsFilesNative = Pick<AppleFilesNative, 'read' | 'release'> & {
    /** Zero opens the file dialog. Any other number is a dropped or pasted file. */
    pick(ticket: number): Promise<ApplePickedFile | null>
    /** Resolves to false when the person closes the dialog. */
    save(name: string, bytesBase64: string): Promise<boolean>
}

export function createWindowsFileOperations(native: WindowsFilesNative): HostFileOperations {
    const handles: AppleFilesNative = {
        pick: () => native.pick(0),
        read: (id, offset, length) => native.read(id, offset, length),
        release: (id) => native.release(id),
    }
    return {
        async pick({ ticket }) {
            const picked = await native.pick(ticket ?? 0)
            return picked && appleHandle(handles, picked)
        },
        async save({ name, bytes }) {
            return await native.save(name?.trim() || 'download', encodeBase64(bytes)) ? undefined : false
        },
    }
}
