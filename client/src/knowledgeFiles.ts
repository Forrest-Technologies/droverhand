// Which files of a chosen folder are pages. Only their paths decide it, before any file is read.

import type { ChosenFolder } from './knowledgeHandlers.ts'
import { decodeUtf8 } from './speech.ts'

export type FolderFile = { path: string; read: () => Promise<Uint8Array> }

/** The paths are counted from the chosen folder, so its own name is not a folder of the base. */
export async function pagesOfFolder(files: FolderFile[]): Promise<ChosenFolder> {
    const pages: ChosenFolder['files'] = []
    let others = 0
    for (const { path, read } of files) {
        const names = path.split('/').slice(1)
        if (!/\.md$/i.test(path) || !names.length || names.some(name => name.startsWith('.'))) {
            others++
            continue
        }
        const bytes = await read()
        try {
            pages.push({ path: names.join('/'), text: decodeUtf8(bytes, () => new Error('This file is not text.')) })
        } catch {
            others++
        }
    }
    return { files: pages, others }
}
