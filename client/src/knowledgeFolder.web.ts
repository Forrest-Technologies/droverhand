import { pagesOfFolder } from './knowledgeFiles'
import type { ChosenFolder } from './knowledgeHandlers'

type FolderInput = {
    type: string
    multiple: boolean
    webkitdirectory?: boolean
    files: ArrayLike<{ name: string; webkitRelativePath: string; arrayBuffer(): Promise<ArrayBuffer> }> | null
    onchange: (() => void) | null
    oncancel: (() => void) | null
    click(): void
}
const page = (globalThis as unknown as { document: { createElement(name: 'input'): FolderInput } }).document

/** Undefined in a browser that opens files only. */
export const chooseFolder: (() => Promise<ChosenFolder | null>) | undefined =
    'webkitdirectory' in page.createElement('input') ? choose : undefined

function choose() {
    return new Promise<ChosenFolder | null>((done, fail) => {
        const input = page.createElement('input')
        input.type = 'file'
        input.multiple = true
        input.webkitdirectory = true
        input.oncancel = () => done(null)
        input.onchange = () => {
            const files = Array.from(input.files ?? [])
            pagesOfFolder(files.map(file => ({
                path: file.webkitRelativePath || file.name,
                read: async () => new Uint8Array(await file.arrayBuffer()),
            }))).then(done, fail)
        }
        input.click()
    })
}
