// JPEG bounds for a live-avatar picture. Matches the Apple decoder: long edge 1280, 1280×720 pixels.

export const avatarJpegLimits = {
    maxLongEdge: 1280,
    maxPixels: 1280 * 720,
} as const

export type JpegSize = { width: number; height: number }

/** True when the bytes start with a JPEG SOI marker. */
export function isJpeg(bytes: Uint8Array): boolean {
    return bytes.byteLength >= 3 && bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff
}

/**
 * Reads width and height from the first SOF marker.
 * Returns null when the bytes are not a displayable JPEG within the avatar bounds.
 */
export function readJpegSize(bytes: Uint8Array): JpegSize | null {
    if (!isJpeg(bytes) || bytes.byteLength < 11) return null
    let offset = 2
    while (offset + 3 < bytes.byteLength) {
        if (bytes[offset] !== 0xff) return null
        while (offset < bytes.byteLength && bytes[offset] === 0xff) offset += 1
        if (offset >= bytes.byteLength) return null
        const marker = bytes[offset] ?? 0
        offset += 1
        if (marker === 0xd8 || marker === 0xd9 || (marker >= 0xd0 && marker <= 0xd7) || marker === 0x01) {
            continue
        }
        if (marker === 0xda) return null
        if (offset + 1 >= bytes.byteLength) return null
        const length = ((bytes[offset] ?? 0) << 8) | (bytes[offset + 1] ?? 0)
        if (length < 2 || offset + length > bytes.byteLength) return null
        if (marker === 0xc0 || marker === 0xc1 || marker === 0xc2) {
            if (length < 8) return null
            const height = ((bytes[offset + 3] ?? 0) << 8) | (bytes[offset + 4] ?? 0)
            const width = ((bytes[offset + 5] ?? 0) << 8) | (bytes[offset + 6] ?? 0)
            if (width <= 0 || height <= 0) return null
            const longEdge = width > height ? width : height
            if (longEdge > avatarJpegLimits.maxLongEdge) return null
            if (width * height > avatarJpegLimits.maxPixels) return null
            return { width, height }
        }
        offset += length
    }
    return null
}

/** Copies a JPEG the host may show. Invalid or oversized pictures are refused. */
export function acceptAvatarJpeg(bytes: Uint8Array): Uint8Array | null {
    if (!readJpegSize(bytes)) return null
    return bytes.slice()
}
