// In-memory file host for the disposable smoke. Saves stay in this process and
// never touch a real device, picker, or identity.

export function sampleFiles() {
    const saved = []
    return {
        saved,
        async pick() {
            return null
        },
        async save(file) {
            saved.push({
                name: file.name,
                contentType: file.contentType,
                bytes: file.bytes instanceof Uint8Array ? file.bytes : new Uint8Array(file.bytes ?? []),
            })
        },
    }
}
