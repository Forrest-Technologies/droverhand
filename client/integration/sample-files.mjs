// In-memory file host for the disposable smoke. Picks and saves stay in this process and
// never touch a real device, picker, or identity.

export function sampleFiles() {
    const saved = []
    const picks = []
    const pickRequests = []
    return {
        saved,
        pickRequests,
        queuePick(handle) {
            picks.push(handle)
        },
        async pick(request) {
            pickRequests.push(request ?? null)
            return picks.shift() ?? null
        },
        async save(file) {
            saved.push({
                name: file.name,
                contentType: file.contentType,
                bytes: file.bytes instanceof Uint8Array ? file.bytes.slice() : new Uint8Array(file.bytes ?? []),
            })
        },
    }
}
