type Listener = (picture: string | null) => void

const listeners = new Set<Listener>()
let current: string | null = null

export function showWindowsAvatar(jpegBase64: string | null) {
    current = jpegBase64 && 'data:image/jpeg;base64,' + jpegBase64
    for (const listener of listeners) listener(current)
}

export function subscribeWindowsAvatar(listener: Listener) {
    listeners.add(listener)
    listener(current)
    return () => {
        listeners.delete(listener)
    }
}
