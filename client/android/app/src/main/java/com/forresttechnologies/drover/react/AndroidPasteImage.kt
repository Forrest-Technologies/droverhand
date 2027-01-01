package com.forresttechnologies.drover.react

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.ImageDecoder
import android.os.Build
import android.util.Base64
import java.io.ByteArrayOutputStream
import java.io.File
import java.util.Locale
import kotlin.math.max
import kotlin.math.roundToInt

/**
 * Rules for a picture pasted into the chat composer: which formats, what it is called, how large it
 * may be and the small preview the composer shows while it uploads. The limits match the shared
 * attachment rules in client/src/attachmentBounds.ts and the Apple host.
 */
object AndroidPasteImage {
    const val NOT_SUPPORTED = "Paste a PNG, JPEG, GIF or WebP image."
    const val ONE_AT_A_TIME = "Paste one image at a time."
    const val TOO_MANY_PIXELS = "This picture has more than 32 million pixels."
    const val UNREADABLE = "The pasted image could not be read."
    const val PASTE_AGAIN = "Paste the image again."

    const val MAX_PIXELS: Long = 32_000_000L
    const val THUMBNAIL_PIXELS: Int = 144

    /** Only these formats reach the attachment path. Android also offers HEIC and BMP on some devices. */
    val FORMATS: Map<String, String> = linkedMapOf(
        "image/png" to "png",
        "image/jpeg" to "jpeg",
        "image/gif" to "gif",
        "image/webp" to "webp",
    )

    /** The first offered type the attachment path accepts, or null. */
    fun format(offered: List<String?>): String? =
        offered.firstNotNullOfOrNull { type ->
            type?.trim()?.lowercase(Locale.ROOT)?.takeIf { it in FORMATS }
        }

    fun fileName(format: String): String = "Pasted image." + FORMATS.getValue(format)

    fun exceedsPixels(width: Int, height: Int): Boolean = width.toLong() * height.toLong() > MAX_PIXELS

    /** Fits the longest side into [limit] without enlarging. Never returns a side below 1. */
    fun thumbnailSize(width: Int, height: Int, limit: Int = THUMBNAIL_PIXELS): Pair<Int, Int> {
        val longest = max(width, height)
        if (longest <= limit) return max(width, 1) to max(height, 1)
        val scale = limit.toDouble() / longest
        return max((width * scale).roundToInt(), 1) to max((height * scale).roundToInt(), 1)
    }

    /** What a file's own header says: the type and pixel size. Null when it is not a decodable picture. */
    class Header(val width: Int, val height: Int, val mimeType: String?)

    fun header(file: File): Header? {
        val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(file.path, options)
        if (options.outWidth <= 0 || options.outHeight <= 0) return null
        return Header(options.outWidth, options.outHeight, options.outMimeType?.lowercase(Locale.ROOT))
    }

    /**
     * True for a content address owned by another app. A file path, a missing owner and this app's own
     * provider (which holds staged files) are not. Android ignores a `user@` prefix on the owner.
     */
    fun isForeignContent(scheme: String?, authority: String?, packageName: String): Boolean {
        if (scheme != "content" || authority.isNullOrEmpty()) return false
        val owner = authority.substringAfterLast('@')
        return owner.isNotEmpty() && owner != packageName && !owner.startsWith("$packageName.")
    }

    /**
     * A PNG data address of at most 144 pixels on the longest side, or null when it cannot be made.
     * The decoder scales while it reads, so a large picture is never held at full size.
     */
    fun thumbnail(file: File): String? = try {
        val bitmap = decodeSmall(file)
        val png = ByteArrayOutputStream()
        val written = bitmap.compress(Bitmap.CompressFormat.PNG, 100, png)
        bitmap.recycle()
        if (written) "data:image/png;base64," + Base64.encodeToString(png.toByteArray(), Base64.NO_WRAP) else null
    } catch (_: Exception) {
        null
    } catch (_: OutOfMemoryError) {
        null
    }

    private fun decodeSmall(file: File): Bitmap {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            return ImageDecoder.decodeBitmap(ImageDecoder.createSource(file)) { decoder, info, _ ->
                val (width, height) = thumbnailSize(info.size.width, info.size.height)
                decoder.setTargetSize(width, height)
                decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
            }
        }
        val header = header(file) ?: throw IllegalArgumentException(UNREADABLE)
        var sample = 1
        while (max(header.width, header.height) / (sample * 2) >= THUMBNAIL_PIXELS) sample *= 2
        val decoded = BitmapFactory.decodeFile(file.path, BitmapFactory.Options().apply { inSampleSize = sample })
            ?: throw IllegalArgumentException(UNREADABLE)
        val (width, height) = thumbnailSize(decoded.width, decoded.height)
        if (width == decoded.width && height == decoded.height) return decoded
        return Bitmap.createScaledBitmap(decoded, width, height, true).also { decoded.recycle() }
    }
}
