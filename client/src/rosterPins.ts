import type { Bot } from './client'

// A roster can wait for other requests (such as mention suggestions) before it reaches Chats.
// Track each bot rather than the array because callers may sort or copy the list.
export function rosterPins() {
    let version = 0
    const reads = new WeakMap<Bot, number>()
    const saved = new Map<string, { version: number; pinnedAt?: string }>()
    return {
        async read(response: Promise<Bot[]>) {
            const started = ++version
            const rows = await response
            for (const row of rows) reads.set(row, started)
            return rows
        },
        save(id: string, pinnedAt: string | undefined) {
            saved.set(id, { version: ++version, pinnedAt })
        },
        apply(rows: Bot[]) {
            if (!saved.size) return rows
            return rows.map(row => {
                const pin = saved.get(row.id)
                if (!pin) return row
                const started = reads.get(row) ?? 0
                if (started > pin.version) {
                    saved.set(row.id, { version: started, pinnedAt: row.pinnedAt })
                    return row
                }
                return row.pinnedAt === pin.pinnedAt ? row : { ...row, pinnedAt: pin.pinnedAt }
            })
        },
    }
}
