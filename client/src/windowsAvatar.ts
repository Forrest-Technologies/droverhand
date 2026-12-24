/** `size` changes only when the picture has other dimensions than the one before. */
export type AvatarPicture = { uri: string; size: string }
type Listener = (picture: AvatarPicture | null) => void

const listeners = new Set<Listener>()
let current: AvatarPicture | null = null

export function showWindowsAvatar(jpegBase64: string | null, size = '') {
    current = jpegBase64 ? { uri: 'data:image/jpeg;base64,' + jpegBase64, size } : null
    for (const listener of listeners) listener(current)
}

export function subscribeWindowsAvatar(listener: Listener) {
    listeners.add(listener)
    listener(current)
    return () => {
        listeners.delete(listener)
    }
}
