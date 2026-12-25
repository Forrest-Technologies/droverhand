import { browserStorage } from './push/webHost.ts'
import client from '../package.json' with { type: 'json' }
import type { SendShortcut } from './typing'

export const platformName = 'Browser'

// A narrow desktop window can still have a keyboard. Leave Return to touch keyboards.
export function keyboardShortcuts() {
    const browser = globalThis as { matchMedia?: (query: string) => { matches: boolean } }
    return !browser.matchMedia?.('(pointer: coarse)').matches
}

export function syncShortcut(_shortcut: SendShortcut) {}

// The field handles these keys directly.
export function composerListKeys(_steer: (key: string) => void) {}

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

export const notificationOffers = {
    async read(key: string) {
        const storage = browserStorage()
        return storage ? storage.getItem(key) : 'dismissed'
    },
    async save(key: string, value: string) {
        browserStorage()?.setItem(key, value)
    },
}

// The push worker can read Cache Storage while every tab is closed. Store only the level.
function contentPath(user: string) {
    return '/notification-content/' + encodeURIComponent(user)
}

type PreferenceCache = {
    match(key: string): Promise<{ text(): Promise<string> } | undefined>
    put(key: string, value: Response): Promise<void>
}

function preferences() {
    const browser = globalThis as unknown as { caches: { open(name: string): Promise<PreferenceCache> } }
    return browser.caches.open('drover-notification-settings')
}

export const backgroundPreviews = true

export const notificationContent = {
    async read(_address: string, user: string) {
        const entry = await (await preferences()).match(contentPath(user))
        return entry?.text()
    },
    async save(_address: string, user: string, level: string) {
        await (await preferences()).put(contentPath(user), new Response(level))
    },
}
