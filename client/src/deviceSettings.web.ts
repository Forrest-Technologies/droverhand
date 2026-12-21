import client from '../package.json' with { type: 'json' }
import type { SendShortcut } from './typing'

export const platformName = 'Browser'

// A narrow desktop window can still have a keyboard. Leave Return to touch keyboards.
export function keyboardShortcuts() {
    const browser = globalThis as { matchMedia?: (query: string) => { matches: boolean } }
    return !browser.matchMedia?.('(pointer: coarse)').matches
}

export function syncShortcut(_shortcut: SendShortcut) {}

// These are static artifacts alongside app.js, independent of the signed-in session.
async function asset(path: string, type: string) {
    const options = { credentials: 'omit', redirect: 'error' } as const
    const response = await fetch(path, options)
    if (!response.ok || response.headers.get('content-type')?.split(';')[0] !== type)
        throw new Error('Missing client file.')
    return response
}

export async function buildInfo() {
    const response = await asset('/manifest.json', 'application/json')
    const manifest = await response.json() as { files?: Record<string, unknown> }
    const digest = manifest.files?.['app.js']
    if (typeof digest !== 'string' || !/^[a-f0-9]{64}$/.test(digest)) throw new Error('Missing build hash.')
    return { version: client.version, build: digest.slice(0, 12) }
}

export async function notices() {
    return (await asset('/THIRD-PARTY-NOTICES.txt', 'text/plain')).text()
}

// Browser zoom already scales the whole page and owns its shortcuts.
export function useWorkspaceZoom() { return 1 }
