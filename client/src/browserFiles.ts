// Browser file operations. Screens never import this; the browser entry passes it as `files`.

import { attachmentReadBytes, maxAttachmentNameLength } from './attachmentBounds.ts'
import type { HostFileOperations, HostPickedFile, HostPickResult } from './attachmentHost.ts'

export type BrowserFile = {
    name: string
    size: number
    type?: string
    slice(start: number, end: number): { arrayBuffer(): Promise<ArrayBuffer> }
}

export type BrowserFileHost = {
    pick?: (request: { purpose: 'attachment' | 'portrait' | 'project' }) => Promise<BrowserFile | null>
    save?: (file: { name: string; contentType: string; bytes: Uint8Array }) => Promise<void>
}

const unavailable = 'The file picker is unavailable on this page.'
const unreadable = 'The file could not be read.'
const badName = 'This file name cannot be sent.'
const cannotKeep = 'This page cannot keep that file.'
const portraitMaxBytes = 4 * 1024 * 1024
const portraitTypes = new Set(['image/png', 'image/jpeg', 'image/webp'])
const downloadHoldMs = 60_000

export function createBrowserFileOperations(host: BrowserFileHost = {}): HostFileOperations {
    return {
        async pick(request) {
            if (request.ticket !== undefined) {
                const file = transfers.get(request.ticket)
                transfers.delete(request.ticket)
                return file && request.purpose === 'attachment' ? browserHandle(file, 'attachment') : { problem: unreadable }
            }
            const pick = host.pick ?? pickBrowserFile
            const picked = await pick({ purpose: request.purpose })
            if (!picked) return null
            return browserHandle(picked, request.purpose)
        },
        async save(file) {
            const name = safeDownloadName(file.name)
            if (host.save) {
                await host.save({ name, contentType: file.contentType, bytes: file.bytes })
                return
            }
            saveBrowserFile({ name, contentType: file.contentType, bytes: file.bytes })
        },
    }
}

export function browserFileName(name: string): string | null {
    const trimmed = name.trim()
    if (!trimmed || trimmed === '.' || trimmed === '..') return null
    if (trimmed.length > maxAttachmentNameLength) return null
    if (/[\\/\0\r\n]/.test(trimmed) || trimmed.includes('..')) return null
    return trimmed
}

function browserHandle(picked: BrowserFile, purpose: 'attachment' | 'portrait' | 'project'): HostPickResult {
    const name = browserFileName(picked.name)
    if (!name) return { problem: badName }
    if (!Number.isSafeInteger(picked.size) || picked.size < 0) return { problem: unreadable }
    if (purpose === 'portrait') {
        const type = (picked.type ?? '').split(';', 1)[0]?.trim().toLowerCase() ?? ''
        if (!portraitTypes.has(type)) return { problem: 'Choose a PNG, JPEG, or WebP picture.' }
        if (picked.size > portraitMaxBytes) return { problem: 'This picture is larger than 4 MB.' }
    }
    let released = false
    const handle: HostPickedFile = {
        localId: `browser-${name}-${picked.size}`,
        name,
        size: picked.size,
        contentType: picked.type,
        async *read(signal: AbortSignal) {
            let offset = 0
            while (true) {
                if (released) throw new Error('The file is no longer available.')
                if (signal.aborted) throw abortError()
                const end = picked.size > 0 ? Math.min(offset + attachmentReadBytes, picked.size) : offset + attachmentReadBytes
                const buffer = await picked.slice(offset, end).arrayBuffer()
                const chunk = new Uint8Array(buffer)
                if (chunk.byteLength === 0) return
                yield chunk
                offset += chunk.byteLength
                if (picked.size > 0 && offset >= picked.size) return
            }
        },
        release() {
            released = true
        },
    }
    return handle
}

async function pickBrowserFile(request: { purpose: 'attachment' | 'portrait' | 'project' }): Promise<BrowserFile | null> {
    const document = pageDocument()
    if (!document?.createElement) throw new Error(unavailable)
    const input = document.createElement('input') as InputLike
    input.type = 'file'
    input.accept = request.purpose === 'portrait' ? 'image/png,image/jpeg,image/webp' : '*/*'
    input.hidden = true
    document.body?.appendChild(input)
    return new Promise((resolve, reject) => {
        let settled = false
        const finish = (file: BrowserFile | null) => {
            if (settled) return
            settled = true
            input.onchange = null
            input.oncancel = null
            input.remove?.()
            resolve(file)
        }
        input.onchange = () => {
            finish(input.files?.[0] ?? null)
        }
        input.oncancel = () => finish(null)
        try {
            input.click()
        } catch (error) {
            input.remove?.()
            reject(error instanceof Error ? error : new Error(unavailable))
        }
    })
}

function saveBrowserFile(file: { name: string; contentType: string; bytes: Uint8Array }) {
    const document = pageDocument()
    const BlobCtor = (globalThis as { Blob?: new (parts: unknown[], options?: { type?: string }) => unknown }).Blob
    const urls = (globalThis as { URL?: { createObjectURL(blob: unknown): string; revokeObjectURL(url: string): void } }).URL
    if (!document?.createElement || !BlobCtor || !urls?.createObjectURL) {
        throw new Error(cannotKeep)
    }
    // A downloaded document must never become active content at a blob URL on the app origin.
    const blob = new BlobCtor([file.bytes], { type: 'application/octet-stream' })
    const href = urls.createObjectURL(blob)
    const link = document.createElement('a') as AnchorLike
    link.href = href
    link.download = file.name
    link.rel = 'noopener'
    link.hidden = true
    document.body?.appendChild(link)
    try {
        link.click()
    } finally {
        link.remove()
        // Keep the blob URL until the browser has consumed the click.
        const timer = setTimeout(() => urls.revokeObjectURL(href), downloadHoldMs) as { unref?: () => void }
        timer.unref?.()
    }
}

function safeDownloadName(name: string | null): string {
    const safe = name ? browserFileName(name) : null
    return safe ?? 'download'
}

function pageDocument():
    | {
          createElement(tag: string): unknown
          body?: { appendChild(node: unknown): void }
      }
    | undefined {
    return (globalThis as { document?: { createElement(tag: string): unknown; body?: { appendChild(node: unknown): void } } })
        .document
}

type InputLike = {
    type: string
    accept: string
    hidden: boolean
    files?: ArrayLike<BrowserFile>
    onchange: (() => void) | null
    oncancel: (() => void) | null
    click(): void
    remove?(): void
}

type AnchorLike = {
    href: string
    download: string
    rel: string
    hidden: boolean
    click(): void
    remove(): void
}

function abortError(): Error {
    const error = new Error('The upload was cancelled.')
    error.name = 'AbortError'
    return error
}

type Transfer = { files: ArrayLike<BrowserFile>; types: readonly string[] }
type TransferEvent = {
    type: string
    clipboardData?: Transfer
    dataTransfer?: Transfer
    preventDefault(): void
}
type ComposerField = {
    addEventListener(type: string, listener: (event: TransferEvent) => void): void
    removeEventListener(type: string, listener: (event: TransferEvent) => void): void
}

let nextTicket = 0
const transfers = new Map<number, BrowserFile>()

export function composerTransfers(receive: (ticket?: number, problem?: string) => void, field: unknown) {
    const target = field as ComposerField | null
    if (!target?.addEventListener) return () => {}
    const events = ['paste', 'dragover', 'drop']
    function accept(event: TransferEvent) {
        const data = event.clipboardData ?? event.dataTransfer
        if (!data || (!data.files.length && !Array.from(data.types).includes('Files'))) return
        event.preventDefault()
        if (event.type === 'dragover') return
        if (data.files.length > 1) return receive(undefined, 'Attach one file at a time.')
        const file = data.files[0]
        if (!file || !file.size) return receive(undefined, 'Choose a nonempty file with Attach file.')
        // The normal attach action claims the file synchronously. A busy or closed
        // composer must never leave a pending transfer for a different draft.
        const ticket = ++nextTicket
        transfers.set(ticket, file)
        try {
            receive(ticket)
        } finally {
            transfers.delete(ticket)
        }
    }
    for (const name of events) target.addEventListener(name, accept)
    return () => {
        for (const name of events) target.removeEventListener(name, accept)
    }
}
