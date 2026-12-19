package com.forresttechnologies.drover.react

import java.util.Base64

/**
 * Decodes a DroverHttp request body. JSON stays UTF-8. File bytes travel as
 * Base64 so a string body cannot rewrite them.
 */
object AndroidHttpBody {
    const val MAX_BYTES: Int = 64 * 1024 * 1024
    const val UNOPENABLE = "The request could not be opened."
    const val OVERSIZE = "The body is larger than the limit."

    fun decode(text: String?, base64: String?): ByteArray? {
        if (text != null && base64 != null) throw IllegalArgumentException(UNOPENABLE)
        if (base64 != null) return decodeBase64(base64)
        if (text == null) return null
        val bytes = text.toByteArray(Charsets.UTF_8)
        if (bytes.size > MAX_BYTES) throw IllegalArgumentException(OVERSIZE)
        return bytes
    }

    private fun decodeBase64(value: String): ByteArray {
        if (value.length > maxBase64Chars()) throw IllegalArgumentException(OVERSIZE)
        if (value.length % 4 != 0 || !BASE64.matches(value)) throw IllegalArgumentException(UNOPENABLE)
        val decoded = try {
            Base64.getDecoder().decode(value)
        } catch (_: IllegalArgumentException) {
            throw IllegalArgumentException(UNOPENABLE)
        }
        if (decoded.size > MAX_BYTES) throw IllegalArgumentException(OVERSIZE)
        return decoded
    }

    private fun maxBase64Chars(): Int = ((MAX_BYTES + 2) / 3) * 4

    private val BASE64 = Regex("^[A-Za-z0-9+/]*={0,2}$")
}
