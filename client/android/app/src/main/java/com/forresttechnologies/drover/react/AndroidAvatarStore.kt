package com.forresttechnologies.drover.react

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import java.util.concurrent.CopyOnWriteArrayList

/**
 * Holds the latest decoded live-avatar picture for [DroverLiveAvatarView].
 * Decode failures leave the still face. Nothing is written to disk.
 */
class AndroidAvatarStore(
    private val decodeBitmap: (ByteArray) -> Bitmap? = ::decodeJpeg,
) {
    enum class Face { STILL, LIVE, STALLED }

    fun interface Listener {
        fun onAvatarChanged()
    }

    private val listeners = CopyOnWriteArrayList<Listener>()
    private val lock = Any()

    @Volatile
    var face: Face = Face.STILL
        private set

    @Volatile
    var bitmap: Bitmap? = null
        private set

    @Volatile
    var width: Int = 0
        private set

    @Volatile
    var height: Int = 0
        private set

    @Volatile
    var generation: Int = 0
        private set

    fun addListener(listener: Listener) {
        listeners.addIfAbsent(listener)
    }

    fun removeListener(listener: Listener) {
        listeners.remove(listener)
    }

    fun showLiveJpeg(jpeg: ByteArray): Boolean {
        val size = AndroidAvatarJpeg.readSize(jpeg) ?: return false
        val decoded = try {
            decodeBitmap(jpeg)
        } catch (_: Exception) {
            null
        } ?: return false
        synchronized(lock) {
            recycleLocked()
            bitmap = decoded
            width = if (decoded.width > 0) decoded.width else size.width
            height = if (decoded.height > 0) decoded.height else size.height
            face = Face.LIVE
            generation += 1
        }
        publish()
        return true
    }

    fun showStill() {
        clear(Face.STILL)
    }

    fun showStalled() {
        clear(Face.STALLED)
    }

    private fun clear(next: Face) {
        synchronized(lock) {
            recycleLocked()
            width = 0
            height = 0
            face = next
            generation += 1
        }
        publish()
    }

    private fun recycleLocked() {
        bitmap?.recycle()
        bitmap = null
    }

    private fun publish() {
        for (listener in listeners) listener.onAvatarChanged()
    }

    companion object {
        val shared = AndroidAvatarStore()

        fun decodeJpeg(jpeg: ByteArray): Bitmap? {
            if (AndroidAvatarJpeg.readSize(jpeg) == null) return null
            val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeByteArray(jpeg, 0, jpeg.size, bounds)
            if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null
            val longEdge = if (bounds.outWidth > bounds.outHeight) bounds.outWidth else bounds.outHeight
            if (longEdge > AndroidAvatarJpeg.MAX_LONG_EDGE) return null
            if (bounds.outWidth * bounds.outHeight > AndroidAvatarJpeg.MAX_PIXELS) return null
            val options = BitmapFactory.Options().apply {
                inPreferredConfig = Bitmap.Config.ARGB_8888
                inScaled = false
            }
            return BitmapFactory.decodeByteArray(jpeg, 0, jpeg.size, options)
        }
    }
}
