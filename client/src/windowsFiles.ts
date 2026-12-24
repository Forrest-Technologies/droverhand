// Windows host file operations. The native module lives in client/windows/app.

import { appleHandle, decodeBase64, encodeBase64, type AppleFilesNative, type ApplePickedFile } from './appleFiles.ts'
import type { HostFileOperations } from './attachmentHost.ts'
import { pagesOfFolder } from './knowledgeFiles.ts'
import type { ChosenFolder } from './knowledgeHandlers.ts'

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

export type WindowsPagesNative = {
    /** The path of every page in a folder that the person chooses, or null when they close the dialog. */
    pickPages(): Promise<{ paths: string[]; others: number; closed: number } | null>
    /** Takes a place in the last answer of pickPages, never a path. */
    readPage(place: number): Promise<string>
}

export function createWindowsFolderChoice(native: WindowsPagesNative) {
    return async (): Promise<ChosenFolder | null> => {
        const chosen = await native.pickPages()
        if (!chosen) return null
        const folder = await pagesOfFolder(chosen.paths.map((path, place) => ({
            path, read: async () => decodeBase64(await native.readPage(place)),
        })))
        return { ...folder, others: folder.others + chosen.others, closed: chosen.closed }
    }
}
