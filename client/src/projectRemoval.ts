// Contract v1 validators, bounds, filename sanitization, and result shapes for
// projects.removal: DownloadProjectFile, RemoveProjectFile, and RemoveProject.
//
// Pure functions only — no network, storage, or host side effects.

import { fileRuleBytes, isUuid, maxAttachmentNameLength } from './attachmentBounds.ts'
import { attachmentMaxBytes } from './attachmentFetch.ts'
import { ProjectProblem, projectIdOf } from './projects.ts'
import { decodeUtf8 } from './speech.ts'

const emptyId = '00000000-0000-0000-0000-000000000000'

/** Hard client ceiling for one downloaded project file, matching the attachment buffer cap. */
export const projectFileDownloadMaxBytes = attachmentMaxBytes

/** Response size cap for GET /api/spaces/{spaceId}/files/rules. */
export const projectRulesMaxBytes = 64 * 1024

/** Response size cap for application/problem+json error payloads. */
export const projectProblemMaxBytes = 64 * 1024

export type ProjectFileDownloadReceipt = {
    projectId: string
    fileId: string
    name: string
    contentType: string
    size: number
    receipt: string
}

export type RemovedProjectFile = {
    projectId: string
    fileId: string
    removed: true
}

export type RemovedProject = {
    projectId: string
    removed: true
}

export type DownloadProjectFileInput = {
    projectId: string
    fileId: string
    fallbackName: string | null
    signal: AbortSignal | undefined
}

export type RemoveProjectFileInput = {
    projectId: string
    fileId: string
    signal: AbortSignal | undefined
}

export type RemoveProjectInput = {
    projectId: string
    signal: AbortSignal | undefined
}

export function projectFileIdOf(args: Record<string, unknown>): string {
    const value = args.file
    if (typeof value !== 'string' || !isUuid(value) || value === emptyId) {
        throw new ProjectProblem('Choose a project file first.')
    }
    return value
}

export function downloadProjectFileInputOf(args: Record<string, unknown>): DownloadProjectFileInput {
    const projectId = projectIdOf(args)
    const fileId = projectFileIdOf(args)
    const signal = signalOf(args.signal)
    let fallbackName: string | null = null
    if (args.name !== undefined && args.name !== null) {
        if (typeof args.name !== 'string') {
            throw new ProjectProblem('This file name cannot be saved.')
        }
        fallbackName = safeProjectFileName(args.name)
    }
    return { projectId, fileId, fallbackName, signal }
}

export function removeProjectFileInputOf(args: Record<string, unknown>): RemoveProjectFileInput {
    const projectId = projectIdOf(args)
    const fileId = projectFileIdOf(args)
    if (args.confirmed !== true) {
        throw new ProjectProblem('Confirm removing this project file before deleting it.')
    }
    return { projectId, fileId, signal: signalOf(args.signal) }
}

export function removeProjectInputOf(args: Record<string, unknown>): RemoveProjectInput {
    const projectId = projectIdOf(args)
    if (args.confirmed !== true) {
        throw new ProjectProblem('Confirm removing this project before deleting it.')
    }
    return { projectId, signal: signalOf(args.signal) }
}

export function boundDownloadLimit(serverMaxFileBytes: number): number {
    if (!Number.isSafeInteger(serverMaxFileBytes) || serverMaxFileBytes < 1) {
        throw new ProjectProblem('The server’s file rules could not be read.')
    }
    return Math.min(serverMaxFileBytes, projectFileDownloadMaxBytes)
}

export function readFileRulesBytes(bytes: Uint8Array): number {
    const raw = decodeUtf8(bytes, () => new ProjectProblem('The server’s file rules could not be read.'))
    let parsed: unknown
    try {
        parsed = JSON.parse(raw) as unknown
    } catch {
        throw new ProjectProblem('The server’s file rules could not be read.')
    }
    try {
        return boundDownloadLimit(fileRuleBytes(parsed))
    } catch (error) {
        if (error instanceof ProjectProblem) throw error
        throw new ProjectProblem('The server’s file rules could not be read.')
    }
}

export function contentLengthOf(value: string | null): number | null {
    if (!value) return null
    const trimmed = value.trim()
    if (!/^(0|[1-9]\d*)$/.test(trimmed)) return null
    const parsed = Number(trimmed)
    return Number.isSafeInteger(parsed) ? parsed : Number.POSITIVE_INFINITY
}

export function mediaTypeOf(value: string | null): string {
    return value?.split(';', 1)[0]?.trim().toLowerCase() || 'application/octet-stream'
}

export function dispositionOf(value: string | null): 'attachment' | 'inline' {
    if (!value) return 'inline'
    const kind = value.split(';', 1)[0]?.trim().toLowerCase()
    return kind === 'attachment' ? 'attachment' : 'inline'
}

export function safeProjectFileName(value: string | null): string | null {
    if (typeof value !== 'string') return null
    const trimmed = value.trim()
    if (!trimmed || trimmed === '.' || trimmed === '..') return null
    if (trimmed.length > maxAttachmentNameLength) return null
    if (/[\\/\x00-\x1f\x7f]/.test(trimmed) || trimmed.includes('..')) return null
    return trimmed
}

export function headerFileNameOf(value: string | null): string | null {
    if (!value) return null
    const star = /filename\*=(?:UTF-8|utf-8)''([^;]+)/.exec(value)
    if (star?.[1]) {
        try {
            return safeProjectFileName(decodeURIComponent(star[1].trim()))
        } catch {
            return null
        }
    }
    const quoted = /filename="([^"]*)"/.exec(value)
    if (quoted?.[1] !== undefined) return safeProjectFileName(quoted[1])
    const plain = /filename=([^;]+)/.exec(value)
    if (plain?.[1] !== undefined) return safeProjectFileName(plain[1].trim())
    return null
}

export function resolveSavedFileName(headerDisposition: string | null, fallbackName: string | null): string {
    return headerFileNameOf(headerDisposition) ?? safeProjectFileName(fallbackName) ?? 'download'
}

function signalOf(value: unknown): AbortSignal | undefined {
    if (value === undefined) return undefined
    if (
        typeof value !== 'object' ||
        value === null ||
        typeof (value as AbortSignal).aborted !== 'boolean' ||
        typeof (value as AbortSignal).addEventListener !== 'function'
    ) {
        throw new ProjectProblem('The cancel signal could not be read.')
    }
    return value as AbortSignal
}
