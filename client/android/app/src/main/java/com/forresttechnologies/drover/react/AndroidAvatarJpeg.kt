package com.forresttechnologies.drover.react

/**
 * JPEG bounds for a live-avatar picture. Matches the Apple decoder: long edge 1280, 1280×720 pixels.
 * Header parsing stays on the JVM so unit tests do not need a device decoder.
 */
object AndroidAvatarJpeg {
    const val MAX_LONG_EDGE = 1280
    const val MAX_PIXELS = 1280 * 720

    data class Size(val width: Int, val height: Int)

    fun isJpeg(bytes: ByteArray): Boolean =
        bytes.size >= 3 &&
            bytes[0] == 0xff.toByte() &&
            bytes[1] == 0xd8.toByte() &&
            bytes[2] == 0xff.toByte()

    fun readSize(bytes: ByteArray): Size? {
        if (!isJpeg(bytes) || bytes.size < 11) return null
        var offset = 2
        while (offset + 3 < bytes.size) {
            if (bytes[offset] != 0xff.toByte()) return null
            while (offset < bytes.size && bytes[offset] == 0xff.toByte()) offset += 1
            if (offset >= bytes.size) return null
            val marker = bytes[offset].toInt() and 0xff
            offset += 1
            if (marker == 0xd8 || marker == 0xd9 || marker in 0xd0..0xd7 || marker == 0x01) continue
            if (marker == 0xda) return null
            if (offset + 1 >= bytes.size) return null
            val length = ((bytes[offset].toInt() and 0xff) shl 8) or (bytes[offset + 1].toInt() and 0xff)
            if (length < 2 || offset + length > bytes.size) return null
            if (marker == 0xc0 || marker == 0xc1 || marker == 0xc2) {
                if (length < 8) return null
                val height = ((bytes[offset + 3].toInt() and 0xff) shl 8) or (bytes[offset + 4].toInt() and 0xff)
                val width = ((bytes[offset + 5].toInt() and 0xff) shl 8) or (bytes[offset + 6].toInt() and 0xff)
                if (width <= 0 || height <= 0) return null
                val longEdge = if (width > height) width else height
                if (longEdge > MAX_LONG_EDGE) return null
                if (width * height > MAX_PIXELS) return null
                return Size(width, height)
            }
            offset += length
        }
        return null
    }
}
