// One lane per signed-in space and thread. Reopening a chat waits for its
// preceding writes and any acknowledgement already in flight.
const pending = new Map<string, Promise<void>>()

export function ordered<T>(key: string, work: () => Promise<T>) {
    const result = (pending.get(key) ?? Promise.resolve()).then(work)
    const settled = result
        .then(
            () => {},
            () => {},
        )
        .finally(() => {
            if (pending.get(key) === settled) pending.delete(key)
        })
    pending.set(key, settled)
    return result
}

export function recover(sent: string, next: string) {
    return sent && next ? sent + '\n' + next : sent || next
}
